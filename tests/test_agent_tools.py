"""The agent's tools: read-only, inputs checked against the catalogue (ADR 0017)."""

import asyncio

import pytest

from agent.tools import MemorySource, RestSource, ToolError, Tools

PAYLOADS = {
    "food_price_metric": [
        {
            "name": "food_price_gap_pp",
            "label": "Consumer vs farm-gate gap",
            "unit": "pp",
            "status": "certified",
            "description": "d",
            "sort_order": 1,
        },
        {
            "name": "pass_through_ratio_lag1",
            "label": "Pass-through ratio",
            "unit": "ratio",
            "status": "experimental",
            "description": "d",
            "sort_order": 2,
        },
    ],
    "food_price_alert_rule": [
        {
            "rule_id": "margin_squeeze",
            "label": "Downstream margin squeeze",
            "metric": "food_price_gap_pp",
            "levels": [
                {"severity": "high", "when": "{value} <= -10"},
                {"severity": "medium", "when": "{value} <= -5"},
            ],
        },
        {"rule_id": "stale_data", "label": "Stale", "metric": None, "levels": []},
    ],
    "food_price_country": [
        {"country_iso3": "ESP"},
        {"country_iso3": "FRA"},
        {"country_iso3": "DEU"},
    ],
    "food_price_diamond": [
        {
            "country_iso3": "ESP",
            "year": 2022,
            "food_price_gap_pp": -12.1,
            "pass_through_ratio_lag1": 0.3,
        },
        {
            "country_iso3": "FRA",
            "year": 2022,
            "food_price_gap_pp": -5.0,
            "pass_through_ratio_lag1": None,
        },
        {
            "country_iso3": "DEU",
            "year": 2022,
            "food_price_gap_pp": 1.5,
            "pass_through_ratio_lag1": 0.2,
        },
        {
            "country_iso3": "ESP",
            "year": 2023,
            "food_price_gap_pp": 4.0,
            "pass_through_ratio_lag1": 0.4,
        },
    ],
}


@pytest.fixture
def tools():
    return Tools(MemorySource(PAYLOADS), rollups={"pass_through_ratio_lag1": "none"})


def test_list_metrics_gives_names_units_and_status(tools):
    out = tools.list_metrics()
    assert [m["name"] for m in out["metrics"]] == ["food_price_gap_pp", "pass_through_ratio_lag1"]
    assert out["metrics"][1]["status"] == "experimental"


def test_get_metric_filters_country_and_year(tools):
    out = tools.get_metric("food_price_gap_pp", ["esp"], [2022])
    assert out["rows"] == [
        {"country": "ESP", "year": 2022, "value": -12.1, "alerts": {"margin_squeeze": "high"}}
    ]
    assert out["unit"] == "pp" and "caveat" not in out


def test_unknown_metric_is_refused_not_guessed(tools):
    with pytest.raises(ToolError, match="Unknown metric"):
        tools.get_metric("profit_margin", ["ESP"], [2022])


def test_unknown_country_is_refused(tools):
    with pytest.raises(ToolError, match="XXX"):
        tools.get_metric("food_price_gap_pp", ["XXX"], None)


def test_bad_years_are_refused(tools):
    with pytest.raises(ToolError):
        tools.get_metric("food_price_gap_pp", None, ["last year"])
    with pytest.raises(ToolError):
        tools.compare_countries("food_price_gap_pp", 1999)


def test_experimental_metric_carries_a_caveat(tools):
    assert "experimental" in tools.get_metric("pass_through_ratio_lag1", ["ESP"], [2022])["caveat"]


def test_empty_selection_says_so(tools):
    assert "do not estimate" in tools.get_metric("food_price_gap_pp", ["DEU"], [2023])["note"]


def test_compare_ranks_and_skips_missing_values(tools):
    out = tools.compare_countries("pass_through_ratio_lag1", 2022, top=5)
    assert [r["country"] for r in out["rows"]] == ["ESP", "DEU"]
    low = tools.compare_countries("food_price_gap_pp", 2022, top=1, highest_first=False)
    assert low["rows"][0]["country"] == "ESP"


def test_top_is_bounded(tools):
    with pytest.raises(ToolError):
        tools.compare_countries("food_price_gap_pp", 2022, top=1000)


class RecordingSession:
    def __init__(self):
        self.headers, self.calls = {}, []

    def get(self, url, params=None, timeout=None):
        self.calls.append(("GET", url, params))

        class R:
            def raise_for_status(self):
                pass

            def json(self):
                return []

        return R()

    def __getattr__(self, name):  # post, patch, delete... must never be used
        raise AssertionError(f"RestSource tried to call {name}")


def test_rest_source_only_reads_and_builds_filters():
    s = RecordingSession()
    RestSource("https://x.supabase.co/", "anon", session=s).values(
        "food_price_gap_pp", ["ESP", "FRA"], [2022]
    )
    method, url, params = s.calls[0]
    assert method == "GET" and url.endswith("/rest/v1/food_price_diamond")
    assert params["country_iso3"] == "in.(ESP,FRA)" and params["year"] == "in.(2022)"
    assert params["select"] == "country_iso3,year,value:food_price_gap_pp"


def test_rest_source_cannot_be_pointed_at_another_column_by_the_model(tools):
    # The metric name reaches the REST query only after the catalogue check.
    with pytest.raises(ToolError):
        tools.get_metric("food_price_gap_pp,country_name", None, None)


def test_mcp_server_exposes_exactly_three_tools(tools):
    pytest.importorskip("mcp.server.mcpserver")
    from agent.server import build

    server = build(tools)
    names = sorted(t.name for t in asyncio.run(server.list_tools()))
    assert names == ["aggregate", "compare_countries", "get_metric", "list_metrics"]
    result = asyncio.run(server.call_tool("get_metric", {"metric": "nope"}))
    assert "Unknown metric" in result.content[0].text


def test_alerts_use_the_published_thresholds(tools):
    out = tools.get_metric("food_price_gap_pp", None, [2022])
    by = {r["country"]: r.get("alerts") for r in out["rows"]}
    assert by == {
        "ESP": {"margin_squeeze": "high"},
        "FRA": {"margin_squeeze": "medium"},
        "DEU": None,
    }
    assert out["alert_rules"][0]["rule"] == "margin_squeeze"


def test_severity_reads_abs_and_rejects_anything_else():
    from agent.tools import severity

    levels = [{"severity": "high", "when": "ABS({value}) >= 20"}]
    assert severity(levels, -25) == "high" and severity(levels, 5) is None
    with pytest.raises(ValueError):
        severity([{"severity": "x", "when": "__import__('os')"}], 1)


def test_values_are_rounded_to_two_decimals():
    payloads = PAYLOADS | {
        "food_price_diamond": [{"country_iso3": "ESP", "year": 2022, "food_price_gap_pp": -13.1354}]
    }
    out = Tools(MemorySource(payloads)).get_metric("food_price_gap_pp", ["ESP"], [2022])
    assert out["rows"][0]["value"] == -13.14


def test_aggregate_is_an_unweighted_mean_and_says_so(tools):
    out = tools.aggregate("food_price_gap_pp", 2022)
    assert out["value"] == round((-12.1 - 5.0 + 1.5) / 3, 2) and out["countries"] == 3
    assert (
        "Unweighted" in out["aggregation"] and "not an official EU aggregate" in out["aggregation"]
    )


def test_aggregate_refuses_a_metric_the_catalogue_does_not_roll_up(tools):
    with pytest.raises(ToolError, match="only meaningful per country"):
        tools.aggregate("pass_through_ratio_lag1", 2022)


def test_rollups_come_from_the_real_catalogue():
    from agent.tools import catalogue_rollups

    rollups = catalogue_rollups()
    assert rollups["pass_through_ratio_lag1"] == "none" and rollups["food_price_gap_pp"] == "mean"
