"""The three tools an agent may use (ADR 0017).

They read the published metrics and nothing else. No tool takes SQL, a URL or a
table name from the model: every input is checked against the catalogue, and an
unknown metric, country or year comes back as an error the agent must report.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol

SOURCE_NOTE = (
    "Eurostat (farm-gate and HICP food indices) and World Bank (headline inflation), annual"
)
MAX_ROWS = 300
MAX_TOP = 30


class ToolError(ValueError):
    """An input the catalogue does not allow. The message is meant for the agent to repeat."""


class Source(Protocol):
    def metrics(self) -> list[dict]: ...
    def countries(self) -> list[dict]: ...
    def values(
        self, metric: str, countries: list[str] | None, years: list[int] | None
    ) -> list[dict]: ...


def catalogue_rollups() -> dict[str, str]:
    """How each metric behaves above its grain, from metrics/metrics.yaml (default: mean)."""
    from metrics import build as metrics_build

    return {m["name"]: m.get("rollup", "mean") for m in metrics_build.load()["metrics"]}


AGGREGATE_NOTE = (
    "Unweighted mean of the country values: not an official EU aggregate, not weighted by "
    "population or spend. Say so in the answer."
)


@dataclass
class Tools:
    source: Source
    rollups: dict[str, str] | None = None

    # --- tool 1 -----------------------------------------------------------------
    def list_metrics(self) -> dict:
        rows = sorted(self.source.metrics(), key=lambda m: m.get("sort_order", 0))
        return {
            "metrics": [
                {k: m[k] for k in ("name", "label", "unit", "status", "description")} for m in rows
            ],
            "rules": [
                "Values are per country and year. Percent changes are year-on-year.",
                "If no metric answers the question, say so. Never compute a new formula.",
                "Say when a metric is experimental.",
                "Judge a value only with the alert levels the tools return, never your own.",
                "Averages across countries only through `aggregate`, which applies the catalogue.",
                "If the question does not say which country or period, ask before answering.",
            ],
            "source": SOURCE_NOTE,
        }

    # --- tool 2 -----------------------------------------------------------------
    def get_metric(
        self, metric: str, countries: list[str] | None = None, years: list[int] | None = None
    ) -> dict:
        m = self._metric(metric)
        iso = self._countries(countries)
        yrs = self._years(years)
        rows = self.source.values(m["name"], iso, yrs)
        if len(rows) > MAX_ROWS:
            raise ToolError(
                f"{len(rows)} rows: narrow the countries or years (at most {MAX_ROWS})."
            )
        return self._answer(m, rows)

    # --- tool 3 -----------------------------------------------------------------
    def compare_countries(
        self, metric: str, year: int, top: int = 10, highest_first: bool = True
    ) -> dict:
        m = self._metric(metric)
        (y,) = self._years([year])
        if not 1 <= int(top) <= MAX_TOP:
            raise ToolError(f"top must be between 1 and {MAX_TOP}.")
        rows = [r for r in self.source.values(m["name"], None, [y]) if r["value"] is not None]
        rows.sort(key=lambda r: r["value"], reverse=bool(highest_first))
        return self._answer(m, rows[: int(top)]) | {
            "ranked_by": "highest" if highest_first else "lowest"
        }

    # --- tool 4 -----------------------------------------------------------------
    def aggregate(self, metric: str, year: int, countries: list[str] | None = None) -> dict:
        """The only aggregation allowed: the one the catalogue defines for the metric."""
        m = self._metric(metric)
        (y,) = self._years([year])
        rollup = (self.rollups if self.rollups is not None else catalogue_rollups()).get(
            m["name"], "mean"
        )
        if rollup == "none":
            raise ToolError(
                f"'{m['label']}' has no aggregate across countries in the catalogue: it is only "
                "meaningful per country and year. Do not average it; give country values instead."
            )
        iso = self._countries(countries)
        values = [
            r["value"] for r in self.source.values(m["name"], iso, [y]) if r["value"] is not None
        ]
        if not values:
            raise ToolError("No published values for this selection. Say so; do not estimate.")
        return {
            "metric": m["name"],
            "label": m["label"],
            "unit": m["unit"],
            "year": y,
            "value": _round(sum(values) / len(values)),
            "countries": len(values),
            "aggregation": AGGREGATE_NOTE,
            "source": SOURCE_NOTE,
        }

    # --- checks -----------------------------------------------------------------
    def _metric(self, name: str) -> dict:
        known = {m["name"]: m for m in self.source.metrics()}
        if name not in known:
            raise ToolError(f"Unknown metric '{name}'. Use list_metrics; do not invent one.")
        return known[name]

    def _countries(self, countries: list[str] | None) -> list[str] | None:
        if not countries:
            return None
        known = {c["country_iso3"] for c in self.source.countries()}
        iso = [str(c).strip().upper() for c in countries]
        unknown = [c for c in iso if c not in known]
        if unknown:
            raise ToolError(f"No published data for {', '.join(unknown)} (ISO3 codes, e.g. ESP).")
        return iso

    @staticmethod
    def _years(years: list[int] | None) -> list[int] | None:
        if not years:
            return None
        try:
            out = sorted({int(y) for y in years})
        except (TypeError, ValueError) as exc:
            raise ToolError("Years must be whole numbers, e.g. 2022.") from exc
        if out[0] < 2000 or out[-1] > 2100:
            raise ToolError("Years must be between 2000 and 2100.")
        return out

    def _answer(self, m: dict, rows: list[dict]) -> dict:
        rules = [r for r in self.source.rules() if r.get("metric") == m["name"]]
        answer = {
            "metric": m["name"],
            "label": m["label"],
            "unit": m["unit"],
            "status": m["status"],
            "rows": [_row(r, rules) for r in rows],
            "source": SOURCE_NOTE,
        }
        if rules:
            answer["alert_rules"] = [
                {"rule": r["rule_id"], "label": r["label"], "levels": r["levels"]} for r in rules
            ]
        if m["status"] != "certified":
            answer["caveat"] = f"'{m['label']}' is {m['status']}: say so in the answer."
        if not rows:
            answer["note"] = "No published values for this selection. Say so; do not estimate."
        return answer


_LEVEL = re.compile(r"^\s*(ABS\()?\{value\}\)?\s*(>=|<=|>|<)\s*(-?\d+(?:\.\d+)?)\s*$")


def severity(levels: list[dict], value: float | None) -> str | None:
    """First level whose `when` holds, as written in decisions/rules.yaml (ADR 0014). No eval()."""
    if value is None:
        return None
    for level in levels:
        match = _LEVEL.match(level["when"])
        if not match:
            raise ValueError(f"Unsupported threshold: {level['when']!r}")
        x = abs(value) if match.group(1) else value
        op, limit = match.group(2), float(match.group(3))
        if {">=": x >= limit, "<=": x <= limit, ">": x > limit, "<": x < limit}[op]:
            return level["severity"]
    return None


def _row(r: dict, rules: list[dict]) -> dict:
    out = {"country": r["country_iso3"], "year": r["year"], "value": _round(r["value"])}
    fired = {
        rule["rule_id"]: sev for rule in rules if (sev := severity(rule["levels"], r["value"]))
    }
    if fired:
        out["alerts"] = fired
    return out


def _round(value):
    return None if value is None else round(float(value), 2)


class RestSource:
    """The public demo, through the read-only key the dashboard already uses (ADR 0008).

    Row-level security allows SELECT only. This class only ever sends GET.
    """

    def __init__(self, url: str, key: str, session=None):
        import requests

        self.base = url.rstrip("/") + "/rest/v1/"
        self.http = session or requests.Session()
        self.http.headers.update({"apikey": key, "Authorization": f"Bearer {key}"})

    def _get(self, table: str, params: dict) -> list[dict]:
        r = self.http.get(self.base + table, params=params, timeout=30)
        r.raise_for_status()
        return r.json()

    def metrics(self) -> list[dict]:
        return self._get("food_price_metric", {"select": "*"})

    def countries(self) -> list[dict]:
        return self._get("food_price_country", {"select": "*"})

    def rules(self) -> list[dict]:
        return self._get(
            "food_price_alert_rule",
            {"select": "rule_id,label,metric,levels", "metric": "not.is.null"},
        )

    def values(self, metric, countries, years):
        params = {"select": f"country_iso3,year,value:{metric}", "order": "country_iso3,year"}
        if countries:
            params["country_iso3"] = f"in.({','.join(countries)})"
        if years:
            params["year"] = f"in.({','.join(str(y) for y in years)})"
        return self._get("food_price_diamond", params)


class MemorySource:
    """The same rows as the publisher sends, held in memory: tests and the offline evaluation."""

    def __init__(self, payloads: dict[str, list[dict]]):
        self.p = payloads

    @classmethod
    def from_build(cls, con) -> MemorySource:
        from publish.supabase import keyed_payloads

        return cls(keyed_payloads(con))

    def metrics(self):
        return self.p["food_price_metric"]

    def countries(self):
        return self.p["food_price_country"]

    def rules(self):
        return [r for r in self.p.get("food_price_alert_rule", []) if r.get("metric")]

    def values(self, metric, countries, years):
        return [
            {"country_iso3": r["country_iso3"], "year": r["year"], "value": r.get(metric)}
            for r in self.p["food_price_diamond"]
            if (not countries or r["country_iso3"] in countries)
            and (not years or r["year"] in years)
        ]
