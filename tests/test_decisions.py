import pytest

from decisions import build
from tests.test_transform import es, wb
from transform import run_local


def test_rules_and_playbooks_are_valid_and_generated_files_current():
    _, books = build.load()
    assert {p for plays in books["plays"].values() for p in plays} <= {
        r["id"] for r in books["roles"]
    }
    assert build.main(["--check"]) == 0


def test_market_rules_fire_with_the_right_severity():
    eurostat = [
        es("apri_pi_outa", "ES", 2020, 100.0),
        es("apri_pi_outa", "ES", 2021, 125.0),  # +25% farm-gate: high shock
        es("prc_hicp_aind", "ES", 2020, 100.0),
        es("prc_hicp_aind", "ES", 2021, 103.0),  # gap -22 pp: high squeeze
    ]
    con = run_local.build([wb("ESP", 2021, 2.0)], eurostat)
    fired = {
        r[0]: r[1:]
        for r in con.execute(
            "SELECT rule_id, severity, value FROM decision_alert WHERE country_iso3 = 'ESP'"
        ).fetchall()
    }
    assert fired["farm_gate_shock"] == ("high", pytest.approx(25.0))
    assert fired["margin_squeeze"] == ("high", pytest.approx(-22.0))
    assert "margin_expansion" not in fired


def test_playbook_tables_have_as_many_header_cells_as_row_cells():
    rules, books = build.load()
    doc = build.render_doc(rules, books).splitlines()
    for i, line in enumerate(doc):
        if line.startswith("| Role |"):
            width = line.count("|")
            j = i + 1
            while j < len(doc) and doc[j].startswith("|"):
                assert doc[j].count("|") - doc[j].count("\\|") == width, doc[j]
                j += 1


def _rules_file(tmp_path, mutate):
    import yaml

    raw = yaml.safe_load(build.RULES.read_text())
    mutate(raw["rules"])
    path = tmp_path / "rules.yaml"
    path.write_text(yaml.safe_dump(raw))
    return path


def test_market_rules_read_certified_catalogue_metrics():
    rules, _ = build.load()
    bound = {r["id"]: r["metric"] for r in rules if "metric" in r}
    assert bound == {
        "farm_gate_shock": "producer_price_change_pct",
        "margin_squeeze": "food_price_gap_pp",
        "margin_expansion": "food_price_gap_pp",
        "food_inflation_premium": "food_inflation_premium_pp",
    }
    assert all(r["value"] == f"a.{r['metric']}" for r in rules if "metric" in r)


def test_rule_on_unknown_metric_is_rejected(tmp_path):
    path = _rules_file(tmp_path, lambda rs: rs[0].update(metric="no_such_metric"))
    with pytest.raises(build.RuleError, match="not in metrics"):
        build.load(rules_path=path)


def test_threshold_on_experimental_metric_is_rejected(tmp_path):
    # pass_through_ratio_lag1 is experimental: no alert may rest on it until it is certified
    path = _rules_file(tmp_path, lambda rs: rs[0].update(metric="pass_through_ratio_lag1"))
    with pytest.raises(build.RuleError, match="certified"):
        build.load(rules_path=path)


def test_rule_with_both_metric_and_value_is_rejected(tmp_path):
    path = _rules_file(tmp_path, lambda rs: rs[0].update(value="a.year"))
    with pytest.raises(build.RuleError, match="exactly one"):
        build.load(rules_path=path)


@pytest.mark.parametrize("when", ["{value} >= 1 AND {value} < 5", "LOG({value}) > 1", "{value}"])
def test_conditions_outside_the_portable_grammar_are_rejected(tmp_path, when):
    path = _rules_file(tmp_path, lambda rs: rs[0]["levels"][0].update(when=when))
    with pytest.raises(build.RuleError, match="one comparison"):
        build.load(rules_path=path)


def test_every_play_says_whether_it_needs_client_data():
    _, books = build.load()
    needs = [p["needs"] for plays in books["plays"].values() for p in plays.values()]
    assert len(needs) == 23
    assert needs.count("public") == 6


def test_play_with_unknown_needs_is_rejected(tmp_path):
    import yaml

    raw = yaml.safe_load(build.PLAYBOOKS.read_text())
    raw["plays"]["data_stale"]["hod_retail"]["needs"] = "maybe"
    path = tmp_path / "playbooks.yaml"
    path.write_text(yaml.safe_dump(raw))
    with pytest.raises(build.RuleError, match="needs must be"):
        build.load(playbooks_path=path)
