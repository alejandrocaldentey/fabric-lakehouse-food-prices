import re

from metrics import build as metrics_build
from semantic import check
from tests.test_publish import _con

TMDL = (
    check.metrics_build.ROOT
    / "fabric"
    / "workspace"
    / "FoodPriceTransmission.SemanticModel"
    / "definition"
    / "tables"
)


def _model_measures() -> set[str]:
    names = set()
    for path in TMDL.glob("*.tmdl"):
        names |= {
            m.strip("'") for m in re.findall(r"^\tmeasure (.+?) =", path.read_text(), re.MULTILINE)
        }
    return names


def _referenced(dax: str) -> set[str]:
    return {m.replace("]]", "]") for m in re.findall(r"(?<![\w\]])\[((?:[^\]]|\]\])+)\]", dax)}


class FakeModel:
    """Answers the two DAX queries the way the deployed model should, from the local build."""

    def __init__(self, con, tamper: dict | None = None):
        self.con = con
        self.tamper = tamper or {}
        self.catalogue = metrics_build.load()

    def __call__(self, dax: str):
        table = self.catalogue["table"]
        if "SUMMARIZECOLUMNS" in dax:
            pairs = re.findall(r'\("([A-Z]{3})", (\d{4})\)', dax)
            names = re.findall(r'"([a-z_0-9]+)", \[', dax)
            rows = []
            for c, y in pairs:
                vals = self.con.execute(
                    f"SELECT {', '.join(names)} FROM {table} WHERE country_iso3 = ? AND year = ?",
                    [c, int(y)],
                ).fetchall()[0]
                row = {"dim_country[country_iso3]": c, f"{table}[year]": int(y)}
                row |= {f"[{n}]": self.tamper.get((c, int(y), n), v) for n, v in zip(names, vals)}
                rows.append(row)
            return rows
        year = int(re.search(r"\[year\] = (\d{4})", dax).group(1))
        row = {}
        for m in self.catalogue["metrics"]:
            if m["status"] == "deprecated":
                continue
            v = None
            if m["rollup"] == "mean":
                v = self.con.execute(
                    f"SELECT AVG({m['name']}) FROM {table} WHERE year = ?", [year]
                ).fetchall()[0][0]
            row[f"[{m['name']}]"] = self.tamper.get(("all", year, m["name"]), v)
        for label in check._alert_labels():
            row[f"[{label}]"] = self.tamper.get(("all", year, label))
        return [row]


def test_queries_only_reference_measures_the_model_has():
    measures = _model_measures()
    pairs = [("ESP", 2022), ("DEU", 2021)]
    for dax in (check.grain_query(pairs), check.above_grain_query(2022)):
        refs = _referenced(dax) - {"country_iso3", "year"}
        assert refs and refs <= measures, refs - measures


def test_every_certified_measure_and_alert_is_checked():
    certified = {m["label"] for m in metrics_build.load()["metrics"] if m["status"] == "certified"}
    assert certified <= _referenced(check.grain_query([("ESP", 2022)]))
    assert set(check._alert_labels()) <= _referenced(check.above_grain_query(2022))


def test_sample_is_stable_and_complete():
    con = _con()
    assert check.sample(con) == check.sample(con)
    assert check.sample(con)  # the fixture has one complete country-year


def test_a_model_that_matches_the_build_passes():
    con = _con()
    assert check.compare(con, FakeModel(con)) == []


def test_a_wrong_value_at_the_grain_is_caught():
    con = _con()
    c, y = check.sample(con)[0]
    bad = FakeModel(con, {(c, y, "food_price_gap_pp"): 99.0})
    [m] = check.compare(con, bad)
    assert "Consumer vs farm-gate gap" in m.check and m.actual == 99.0


def test_a_mean_where_the_catalogue_says_none_is_caught():
    con = _con()
    year = max(y for _, y in check.sample(con))
    bad = FakeModel(con, {("all", year, "pass_through_ratio_lag1"): 0.5})
    [m] = check.compare(con, bad)
    assert "Pass-through ratio" in m.check and m.expected is None


def test_a_severity_above_the_grain_is_caught():
    con = _con()
    year = max(y for _, y in check.sample(con))
    label = check._alert_labels()[0]
    [m] = check.compare(con, FakeModel(con, {("all", year, label): "high"}))
    assert label in m.check


def test_dry_run_needs_no_credentials(capsys):
    assert check.main(["--environment", "prod", "--dry-run"]) == 0
    assert "SUMMARIZECOLUMNS" in capsys.readouterr().out


# --- which refresh is ours (7 and 18 Dec 2026: a cancelled automatic refresh failed a good load)
from semantic.check import own_request_id, refresh_outcome

OURS = "ccccdddd-2222-eeee-3333-ffff4444aaaa"
AUTO_CANCELLED = {
    "requestId": "auto-1",
    "refreshType": "Scheduled",
    "status": "Failed",
    "serviceExceptionJson": "The scheduled refresh is cancelled because a new refresh is detected",
}


def test_request_id_comes_from_location():
    headers = {
        "Location": f"https://api.powerbi.com/v1.0/myorg/groups/g/datasets/d/refreshes/{OURS}",
        "x-ms-request-id": "other",
    }
    assert own_request_id(headers) == OURS


def test_request_id_falls_back_to_header():
    assert own_request_id({"x-ms-request-id": OURS}) == OURS


def test_a_cancelled_automatic_refresh_on_top_is_not_our_failure():
    history = [AUTO_CANCELLED, {"requestId": OURS, "status": "Completed"}]
    assert refresh_outcome(history, OURS) == ("ok", "")


def test_our_own_failure_still_fails():
    history = [{"requestId": OURS, "status": "Failed", "serviceExceptionJson": "boom"}]
    assert refresh_outcome(history, OURS) == ("failed", "boom")


def test_our_refresh_not_listed_yet_keeps_waiting():
    assert refresh_outcome([AUTO_CANCELLED], OURS) == ("pending", "")


def test_without_an_id_the_old_behaviour_is_kept():
    assert refresh_outcome([AUTO_CANCELLED], None)[0] == "failed"
