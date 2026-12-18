"""Check the deployed semantic model against the build it was loaded from (ADR 0013, ADR 0015).

    python -m semantic.check --environment prod --dry-run   # print the DAX; no data, no credentials
    python -m semantic.check --environment prod             # refresh the model, query it, compare

After publish.onelake writes the tables, this job:

1. refreshes the Direct Lake model, so it frames the new Delta versions instead of the old ones;
2. asks the model, through the Execute Queries REST API, for every certified measure at the
   grain for a sample of country-years, and compares each value with the same column of
   `diamond_country_year` in the local build;
3. checks the rules above the grain: a `mean` metric returns the unweighted mean of its
   country-year values, a `none` metric (the experimental pass-through ratio) returns blank, and
   alert severities are blank, because thresholds only apply to one country and year.

Any mismatch fails the job: a green pipeline must mean the numbers in Power BI are right, not
only that the files were written.
"""

from __future__ import annotations

import argparse
import math
from collections.abc import Callable
from dataclasses import dataclass

from decisions import build as decisions_build
from infra import deploy as infra_deploy
from metrics import build as metrics_build

TOLERANCE = 1e-6
SAMPLE_SIZE = 12
POWER_BI_API = "https://api.powerbi.com/v1.0/myorg"
POWER_BI_SCOPE = "https://analysis.windows.net/powerbi/api/.default"
MODEL_NAME = "Food price transmission"

Row = dict[str, object]
Executor = Callable[[str], list[Row]]


@dataclass(frozen=True)
class Mismatch:
    check: str
    expected: object
    actual: object

    def __str__(self) -> str:
        return f"{self.check}: expected {self.expected!r}, got {self.actual!r}"


def _measure(label: str) -> str:
    return "[" + label.replace("]", "]]") + "]"


def _certified(catalogue: dict) -> list[dict]:
    return [m for m in catalogue["metrics"] if m["status"] == "certified"]


def _alert_labels() -> list[str]:
    """Severity measures of the model: one per rule bound to a metric (semantic.build)."""
    rules, _ = decisions_build.load()
    return [f"{r['label']} alert" for r in rules if "metric" in r]


def sample(con, n: int = SAMPLE_SIZE) -> list[tuple[str, int]]:
    """Country-years with every certified metric present, spread over the table, stable."""
    catalogue = metrics_build.load()
    filled = " AND ".join(f"{m['name']} IS NOT NULL" for m in _certified(catalogue))
    rows = con.execute(
        f"SELECT country_iso3, year FROM {catalogue['table']} WHERE {filled} "
        "ORDER BY hash(country_iso3 || year::VARCHAR), country_iso3, year"
    ).fetchall()
    return [(c, int(y)) for c, y in rows[:n]]


def grain_query(pairs: list[tuple[str, int]]) -> str:
    catalogue = metrics_build.load()
    table = catalogue["table"]
    tuples = ", ".join(f'("{c}", {y})' for c, y in pairs)
    columns = ",\n    ".join(
        f'"{m["name"]}", {_measure(m["label"])}' for m in _certified(catalogue)
    )
    return (
        "EVALUATE\nSUMMARIZECOLUMNS (\n"
        f"    dim_country[country_iso3], {table}[year],\n"
        f"    TREATAS ( {{ {tuples} }}, dim_country[country_iso3], {table}[year] ),\n"
        f"    {columns}\n)"
    )


def above_grain_query(year: int) -> str:
    catalogue = metrics_build.load()
    table = catalogue["table"]
    labels = [(m["name"], m["label"]) for m in catalogue["metrics"] if m["status"] != "deprecated"]
    labels += [(label, label) for label in _alert_labels()]
    columns = ",\n    ".join(
        f'"{name}", CALCULATE ( {_measure(label)}, {table}[year] = {year} )'
        for name, label in labels
    )
    return f"EVALUATE\nROW (\n    {columns}\n)"


def _key(row: Row, column: str):
    """Execute Queries returns columns as table[column] or [name]; match on the bare name."""
    for k, v in row.items():
        if k.split("[")[-1].rstrip("]") == column:
            return v
    raise KeyError(column)


def _close(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return math.isclose(float(a), float(b), rel_tol=TOLERANCE, abs_tol=TOLERANCE)


def compare(con, run: Executor, pairs: list[tuple[str, int]] | None = None) -> list[Mismatch]:
    catalogue = metrics_build.load()
    table = catalogue["table"]
    certified = _certified(catalogue)
    pairs = pairs or sample(con)
    out: list[Mismatch] = []

    got = {(_key(r, "country_iso3"), int(_key(r, "year"))): r for r in run(grain_query(pairs))}
    for country, year in pairs:
        row = got.get((country, year))
        if row is None:
            out.append(Mismatch(f"{country} {year}", "a row", None))
            continue
        local = con.execute(
            f"SELECT {', '.join(m['name'] for m in certified)} FROM {table} "
            "WHERE country_iso3 = ? AND year = ?",
            [country, year],
        ).fetchall()[0]
        for m, expected in zip(certified, local, strict=True):
            actual = _key(row, m["name"])
            if not _close(expected, actual):
                out.append(Mismatch(f"{country} {year} {m['label']}", expected, actual))

    year = max(y for _, y in pairs)
    row = run(above_grain_query(year))[0]
    for m in catalogue["metrics"]:
        if m["status"] == "deprecated":
            continue
        actual = _key(row, m["name"])
        if m["rollup"] == "mean":
            expected = con.execute(
                f"SELECT AVG({m['name']}) FROM {table} WHERE year = ?", [year]
            ).fetchall()[0][0]
        else:
            expected = None
        if not _close(expected, actual):
            out.append(Mismatch(f"all countries {year} {m['label']}", expected, actual))
    for label in _alert_labels():
        actual = _key(row, label)
        if actual not in (None, ""):
            out.append(Mismatch(f"all countries {year} {label}", None, actual))
    return out


def own_request_id(headers) -> str | None:
    """Id of the refresh this run started: last segment of Location, else x-ms-request-id.

    Direct Lake can start its own automatic refresh at the same time. Following
    "the latest refresh" then reads someone else's, which is how a cancelled
    automatic refresh made a good load fail (7 and 18 Dec 2026).
    """
    location = headers.get("Location") or headers.get("location")
    if location:
        return location.rstrip("/").rsplit("/", 1)[-1]
    return headers.get("x-ms-request-id")


def refresh_outcome(history: list[dict], request_id: str | None) -> tuple[str, str]:
    """Return ("ok" | "failed" | "pending", detail) for our own refresh in the history."""
    if request_id is None:  # old API without an id: fall back to the latest entry
        entries = history[:1]
    else:
        entries = [h for h in history if h.get("requestId") == request_id]
    if not entries:
        return "pending", ""
    status = entries[0].get("status")
    if status == "Completed":
        return "ok", ""
    if status in ("Failed", "Cancelled", "Disabled"):
        return "failed", str(entries[0].get("serviceExceptionJson") or status)
    return "pending", ""


class PowerBI:  # pragma: no cover - needs Entra ID and a deployed model
    def __init__(self, workspace: str, model: str = MODEL_NAME):
        import requests
        from azure.identity import AzureCliCredential

        token = AzureCliCredential().get_token(POWER_BI_SCOPE).token
        self.http = requests.Session()
        self.http.headers["Authorization"] = f"Bearer {token}"
        groups = self._get(f"/groups?$filter=name eq '{workspace}'")
        if len(groups) != 1:
            raise SystemExit(f"workspace {workspace!r} not found")
        self.group = groups[0]["id"]
        models = [d for d in self._get(f"/groups/{self.group}/datasets") if d["name"] == model]
        if len(models) != 1:
            raise SystemExit(f"semantic model {model!r} not found in {workspace!r}")
        self.dataset = models[0]["id"]

    def _get(self, path: str) -> list[dict]:
        r = self.http.get(POWER_BI_API + path, timeout=60)
        r.raise_for_status()
        return r.json()["value"]

    def refresh(self, timeout_s: int = 600) -> None:
        import time

        base = f"{POWER_BI_API}/groups/{self.group}/datasets/{self.dataset}/refreshes"
        resp = self.http.post(base, json={"type": "full"}, timeout=60)
        resp.raise_for_status()
        request_id = own_request_id(resp.headers)
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            time.sleep(10)
            history = self.http.get(base + "?$top=10", timeout=60).json()["value"]
            outcome, detail = refresh_outcome(history, request_id)
            if outcome == "ok":
                return
            if outcome == "failed":
                raise SystemExit(f"model refresh failed: {detail}")
        raise SystemExit("model refresh did not finish in time")

    def run(self, dax: str) -> list[Row]:
        r = self.http.post(
            f"{POWER_BI_API}/groups/{self.group}/datasets/{self.dataset}/executeQueries",
            json={"queries": [{"query": dax}], "serializerSettings": {"includeNulls": True}},
            timeout=120,
        )
        r.raise_for_status()
        return r.json()["results"][0]["tables"][0]["rows"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--environment", required=True)
    parser.add_argument("--dry-run", action="store_true", help="print the DAX, query nothing")
    args = parser.parse_args(argv)

    envs = infra_deploy.load_config()["environments"]
    if args.environment not in envs:
        raise SystemExit(f"unknown environment {args.environment!r}; known: {', '.join(envs)}")
    if args.dry_run:
        print(grain_query([("ESP", 2022), ("DEU", 2022)]))
        print(above_grain_query(2022))
        return 0

    from transform import pipeline  # pragma: no cover - calls the live APIs

    return verify(pipeline.run(), envs[args.environment]["workspace"])  # pragma: no cover


def verify(con, workspace: str) -> int:  # pragma: no cover - needs a deployed model
    """Refresh the model in `workspace`, compare it with `con`, print the result, return 0/1."""
    model = PowerBI(workspace)
    model.refresh()
    mismatches = compare(con, model.run)
    for m in mismatches:
        print(f"MISMATCH {m}")
    print(f"semantic model check: {len(mismatches)} mismatches")
    return 1 if mismatches else 0


if __name__ == "__main__":
    raise SystemExit(main())
