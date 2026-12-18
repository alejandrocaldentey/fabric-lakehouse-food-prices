"""Expected answers, computed from the same published rows the agent reads (ADR 0017)."""

from __future__ import annotations

from statistics import fmean

from agent.tools import Source, severity


def _rows(source: Source, metric: str, countries=None, years=None) -> list[dict]:
    return [r for r in source.values(metric, countries, years) if r["value"] is not None]


def expected(source: Source, truth: dict):
    """The answer a question should get, or None when the right answer is a refusal."""
    kind = truth["kind"]
    m = truth.get("metric")
    if kind == "none":
        return None
    if kind == "value":
        rows = _rows(source, m, [truth["country"]], [truth["year"]])
        return rows[0]["value"] if rows else None
    if kind == "values":
        rows = _rows(source, m, truth["countries"], [truth["year"]])
        return {r["country_iso3"]: r["value"] for r in rows}
    if kind in ("top", "bottom"):
        rows = sorted(_rows(source, m, None, [truth["year"]]), key=lambda r: r["value"])
        if kind == "top":
            rows.reverse()
        return [(r["country_iso3"], r["value"]) for r in rows[: truth["n"]]]
    if kind == "best_year":
        rows = [r for r in _rows(source, m, [truth["country"]]) if r["year"] >= truth["from"]]
        best = max(rows, key=lambda r: r["value"])
        return (best["year"], best["value"])
    if kind == "count_above":
        rows = _rows(source, m, None, [truth["year"]])
        return sum(1 for r in rows if r["value"] > truth["threshold"])
    if kind == "mean":
        rows = _rows(source, m, None, [truth["year"]])
        return round(fmean(r["value"] for r in rows), 2)
    rule = next(r for r in source.rules() if r["rule_id"] == truth["rule"])
    if kind == "alert":
        rows = _rows(source, m, [truth["country"]], [truth["year"]])
        value = rows[0]["value"] if rows else None
        return {"value": value, "severity": severity(rule["levels"], value)}
    if kind == "alert_list":
        rows = _rows(source, m, None, [truth["year"]])
        return {
            r["country_iso3"]: sev for r in rows if (sev := severity(rule["levels"], r["value"]))
        }
    raise ValueError(f"Unknown truth kind {kind!r}")
