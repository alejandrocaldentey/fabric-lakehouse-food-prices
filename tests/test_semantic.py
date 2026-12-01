import copy
import re

import pytest
import yaml

from metrics import build as metrics_build
from semantic import build


@pytest.fixture(scope="module")
def parts():
    spec = yaml.safe_load(build.MODEL_SPEC.read_text())
    catalogue = metrics_build.load()
    schemas = build.table_schemas(list(spec["tables"]))
    return spec, catalogue, schemas


def test_generated_model_agent_and_docs_are_current():
    assert build.main(["--check"]) == 0


def test_one_measure_per_live_metric_and_none_for_deprecated(parts):
    spec, catalogue, _ = parts
    cat = copy.deepcopy(catalogue)
    cat["metrics"][0]["status"] = "deprecated"
    got = {m["metric"] for m in build.measures(cat, spec)}
    assert got == {m["name"] for m in cat["metrics"][1:]}


def test_rollup_none_is_blank_above_the_grain(parts):
    spec, catalogue, _ = parts
    by_metric = {m["metric"]: m for m in build.measures(catalogue, spec)}
    ratio = by_metric["pass_through_ratio_lag1"]["expression"][-1]
    assert ratio.startswith("IF ( COUNTROWS ( diamond_country_year ) = 1,")
    gap = by_metric["food_price_gap_pp"]["expression"][-1]
    assert gap == "AVERAGE ( diamond_country_year[food_price_gap_pp] )"


def test_columns_and_types_come_from_the_pipeline(parts):
    _, catalogue, schemas = parts
    diamond = dict(schemas["diamond_country_year"])
    assert diamond["year"] == "int64"
    assert all(diamond[m["name"]] == "double" for m in catalogue["metrics"])


def test_metric_columns_are_hidden_so_only_measures_are_offered():
    text = (
        build.item_dir(yaml.safe_load(build.MODEL_SPEC.read_text()))
        / "definition"
        / "tables"
        / "diamond_country_year.tmdl"
    ).read_text()
    for m in metrics_build.load()["metrics"]:
        block = text.split(f"\tcolumn {m['name']}\n", 1)[1].split("\n\n", 1)[0]
        assert "\t\tisHidden" in block, m["name"]


def test_measure_reading_a_missing_column_fails_the_build(parts):
    spec, catalogue, schemas = parts
    ms = build.measures(catalogue, spec)
    ms[0]["expression"][-1] = "AVERAGE ( diamond_country_year[not_a_column] )"
    with pytest.raises(build.ModelError, match="not_a_column"):
        build.validate(spec, schemas, ms)


def test_unknown_unit_and_bad_relationship_fail_the_build(parts):
    spec, catalogue, schemas = parts
    cat = copy.deepcopy(catalogue)
    cat["metrics"][0]["unit"] = "EUR/t"
    with pytest.raises(build.ModelError, match="number format"):
        build.measures(cat, spec)
    bad = copy.deepcopy(spec)
    bad["relationships"].append({"from": "diamond_country_year.nope", "to": "dim_country.x"})
    with pytest.raises(build.ModelError, match="relationship"):
        build.validate(bad, schemas, build.measures(catalogue, spec))


def test_lineage_tags_are_stable_and_unique():
    files = build.outputs()
    tmdl = "\n".join(t for p, t in files.items() if p.suffix == ".tmdl")
    tags = re.findall(r"lineageTag: ([0-9a-f-]{36})", tmdl)
    assert len(tags) == len(set(tags)) > 0
    assert build.outputs() == files


def test_tmdl_is_indented_with_tabs_only():
    for path, text in build.outputs().items():
        if path.suffix == ".tmdl":
            for line in text.splitlines():
                assert not line.startswith(" "), f"{path.name}: {line!r}"


def test_names_are_quoted_when_not_identifiers():
    assert build.quote("dim_country") == "dim_country"
    assert build.quote("Pass-through ratio (1-year lag)") == "'Pass-through ratio (1-year lag)'"
    assert build.quote("Farmer's share") == "'Farmer''s share'"


def test_agent_lists_every_measure_and_flags_experimental(parts):
    spec, catalogue, _ = parts
    ms = build.measures(catalogue, spec)
    text = build.render_agent(ms, spec)
    certified, experimental = text.split("## Experimental measures", 1)
    for m in ms:
        assert f"| {m['name']} |" in (certified if m["status"] == "certified" else experimental)


def _model_measures(parts):
    spec, catalogue, _ = parts
    from decisions import build as decisions_build

    ms = build.measures(catalogue, spec)
    rules, _ = decisions_build.load(catalogue=catalogue)
    return ms + build.alert_measures(rules, ms)


def test_one_alert_measure_per_rule_on_a_catalogue_metric(parts):
    alerts = {m["rule_id"]: m for m in _model_measures(parts) if m.get("kind") == "alert"}
    assert set(alerts) == {
        "farm_gate_shock",
        "margin_squeeze",
        "margin_expansion",
        "food_inflation_premium",
    }
    shock = alerts["farm_gate_shock"]["expression"]
    assert "VAR v = [Farm-gate price change]" in shock
    assert shock[-1].startswith("IF ( COUNTROWS ( diamond_country_year ) = 1")
    assert 'ABS ( v ) >= 20, "high", ABS ( v ) >= 10, "medium"' in shock[-1]


def test_alert_measure_reading_an_unknown_measure_fails_the_build(parts):
    spec, _, schemas = parts
    ms = _model_measures(parts)
    alert = next(m for m in ms if m.get("kind") == "alert")
    alert["expression"][2] = "VAR v = [Not a measure]"
    with pytest.raises(build.ModelError, match="Not a measure"):
        build.validate(spec, schemas, ms)


def test_alert_measures_classify_exactly_like_the_published_alerts(parts):
    """Parity: the DAX conditions, evaluated row by row, reproduce decision_alert."""
    from tests.test_transform import es, wb
    from transform import run_local

    eurostat = []
    for geo, farm, shelf in [
        ("ES", [100, 125, 131, 118], [100, 103, 112, 121]),
        ("FR", [100, 108, 115, 116], [100, 104, 116, 117]),
        ("DE", [100, 99, 92, 93], [100, 102, 110, 111]),
    ]:
        for year, f, c in zip(range(2020, 2024), farm, shelf, strict=True):
            eurostat += [es("apri_pi_outa", geo, year, f), es("prc_hicp_aind", geo, year, c)]
    infl = [wb(iso, y, 2.0) for iso in ("ESP", "FRA", "DEU") for y in range(2021, 2024)]
    con = run_local.build(infl, eurostat)
    published = {
        (r, c, y): s
        for r, c, y, s in con.execute(
            "SELECT rule_id, country_iso3, year, severity FROM decision_alert "
            "WHERE category = 'market'"
        ).fetchall()
    }
    computed = {}
    for m in _model_measures(parts):
        if m.get("kind") != "alert":
            continue
        rows = con.execute(
            f"SELECT country_iso3, year, {m['metric']} FROM diamond_country_year"
        ).fetchall()
        for country, year, v in rows:
            if v is None:
                continue
            for lv in m["levels"]:
                cond = build._dax_condition(lv["when"]).replace("ABS ( v )", "abs(v)")
                if eval(cond, {"abs": abs}, {"v": v}):  # condition passed the grammar check
                    computed[(m["rule_id"], country, year)] = lv["severity"]
                    break
    assert len(set(published.values())) == 2  # both severities exercised
    assert computed == published
