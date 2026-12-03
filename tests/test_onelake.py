import pytest
import yaml

from publish import onelake
from tests.test_publish import _con
from transform import run_local

SPEC = yaml.safe_load(onelake.MODEL_SPEC.read_text())


def test_plan_targets_exactly_the_model_tables_by_name():
    p = onelake.plan("prod")
    assert [t.table for t in p.targets] == list(SPEC["tables"])
    assert p.workspace == "food-prices-prod"
    assert p.targets[0].uri == (
        "abfss://food-prices-prod@onelake.dfs.fabric.microsoft.com/"
        "lh_food_prices.Lakehouse/Tables/dbo/dim_country"
    )
    # no workspace or lakehouse id in the target: names only, resolved by OneLake
    assert all(SPEC["source"]["workspace_id"] not in t.uri for t in p.targets)


def test_lakehouse_name_matches_the_direct_lake_expression():
    src = SPEC["source"]
    assert src["expression"] == f"DirectLake - {src['lakehouse']}"


def test_unknown_environment_is_refused():
    with pytest.raises(SystemExit, match="unknown environment"):
        onelake.plan("test")


def test_dry_run_needs_no_credentials(capsys):
    assert onelake.main(["--environment", "prod", "--dry-run"]) == 0
    assert "overwrite diamond_country_year" in capsys.readouterr().out


def test_every_model_table_has_writable_types():
    con = run_local.build([], [])
    for table in SPEC["tables"]:
        onelake.check_types(con, table)


def test_write_round_trips_as_delta(tmp_path):
    from deltalake import DeltaTable

    con = _con()
    p = onelake.plan("prod")
    counts = onelake.write(con, p, uri_for=lambda t: str(tmp_path / t.table))

    for t in p.targets:
        delta = DeltaTable(str(tmp_path / t.table)).to_pyarrow_dataset().to_table()
        assert delta.num_rows == counts[t.table] > 0
        local = [r[0] for r in con.execute(f"DESCRIBE {t.table}").fetchall()]
        assert delta.column_names == local

    # a second load overwrites, it does not append
    onelake.write(con, p, uri_for=lambda t: str(tmp_path / t.table))
    assert (
        DeltaTable(str(tmp_path / "dim_country")).to_pyarrow_dataset().to_table().num_rows
        == counts["dim_country"]
    )


def test_empty_table_never_overwrites_prod(tmp_path):
    con = run_local.build([], [])  # every table empty, as after a failed API call
    with pytest.raises(onelake.LoadError, match="refusing to overwrite prod with empty tables"):
        onelake.write(con, onelake.plan("prod"), uri_for=lambda t: str(tmp_path / t.table))
    assert not any(tmp_path.iterdir())  # nothing written, not even the non-empty tables


def test_column_without_a_lossless_type_is_refused():
    con = _con()
    con.execute("CREATE OR REPLACE TABLE dim_series AS SELECT 1::HUGEINT AS series_code")
    with pytest.raises(onelake.LoadError, match="series_code HUGEINT"):
        onelake.check_types(con, "dim_series")
