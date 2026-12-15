"""Generate the alert SQL and the decision docs from decisions/rules.yaml and playbooks.yaml.

python -m decisions.build          # write the generated files
python -m decisions.build --check  # fail if they are out of date (used in CI)
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import yaml

from metrics import build as metrics_build

ROOT = Path(__file__).resolve().parent.parent
RULES = ROOT / "decisions" / "rules.yaml"
PLAYBOOKS = ROOT / "decisions" / "playbooks.yaml"
SQL_OUT = ROOT / "transform" / "sql" / "09_decision_alert.sql"
DOC_OUT = ROOT / "docs" / "decisions.md"

SEVERITIES = ("high", "medium")
CATEGORIES = {"market", "forecast", "data", "model"}
EXPOSURES = {"cost", "price", "volume", "trust"}
NEEDS = {"public", "client"}  # can the play be built from this repo's public data alone?
PLAY_FIELDS = {"question", "data", "kpi", "horizon", "exposure", "needs"}

# One comparison per level, so the same condition renders as SQL here and as DAX in the
# semantic model (semantic/build.py) without a translator that could drift.
CONDITION = re.compile(
    r"^(?P<arg>ABS\(\{value\}\)|\{value\})\s*(?P<op>>=|<=|>|<)\s*(?P<num>-?\d+(\.\d+)?)$"
)


class RuleError(ValueError):
    pass


def bind_metric(r: dict, catalogue: dict) -> None:
    """Resolve `metric:` to the Diamond column; only certified metrics may carry thresholds."""
    if ("metric" in r) == ("value" in r):
        raise RuleError(f"rule {r['id']}: give exactly one of `metric` or `value`")
    if "metric" not in r:
        return
    if r["scope"] != "country":
        raise RuleError(f"rule {r['id']}: only country rules can test a catalogue metric")
    metrics = {m["name"]: m for m in catalogue["metrics"]}
    m = metrics.get(r["metric"])
    if m is None:
        raise RuleError(f"rule {r['id']}: {r['metric']!r} is not in metrics/metrics.yaml")
    if m["status"] != "certified":
        raise RuleError(
            f"rule {r['id']}: {r['metric']!r} is {m['status']}; thresholds need a certified metric"
        )
    r["value"] = f"a.{r['metric']}"


def load(
    rules_path: Path = RULES, playbooks_path: Path = PLAYBOOKS, catalogue: dict | None = None
) -> tuple[list[dict], dict]:
    rules = yaml.safe_load(rules_path.read_text())["rules"]
    books = yaml.safe_load(playbooks_path.read_text())
    catalogue = catalogue or metrics_build.load()
    roles = {r["id"] for r in books["roles"]}
    ids = set()
    for r in rules:
        if r["id"] in ids:
            raise RuleError(f"duplicate rule {r['id']}")
        ids.add(r["id"])
        if r["category"] not in CATEGORIES or r["scope"] not in {"country", "platform"}:
            raise RuleError(f"rule {r['id']}: bad category or scope")
        bind_metric(r, catalogue)
        for lv in r["levels"]:
            if not CONDITION.match(lv["when"]):
                raise RuleError(
                    f"rule {r['id']}: condition {lv['when']!r} must be one comparison of "
                    "{value} or ABS({value}) with a number"
                )
        if [lv["severity"] for lv in r["levels"]] != [
            s for s in SEVERITIES if s in {lv["severity"] for lv in r["levels"]}
        ]:
            raise RuleError(f"rule {r['id']}: levels must go from most to least severe")
    for rule_id, plays in books["plays"].items():
        if rule_id not in ids:
            raise RuleError(f"playbook for unknown rule {rule_id}")
        unknown = set(plays) - roles
        if unknown:
            raise RuleError(f"playbook {rule_id}: unknown roles {sorted(unknown)}")
        for role_id, play in plays.items():
            if set(play) != PLAY_FIELDS:
                raise RuleError(f"play {rule_id}/{role_id}: fields must be {sorted(PLAY_FIELDS)}")
            if play["exposure"] not in EXPOSURES:
                raise RuleError(
                    f"play {rule_id}/{role_id}: exposure must be one of {sorted(EXPOSURES)}"
                )
            if play["needs"] not in NEEDS:
                raise RuleError(f"play {rule_id}/{role_id}: needs must be one of {sorted(NEEDS)}")
    return rules, books


def _rule_sql(r: dict) -> str:
    value = f"({r['value']})"
    cases = "\n".join(
        f"            WHEN {lv['when'].format(value=value)} THEN '{lv['severity']}'"
        for lv in r["levels"]
    )
    fires = " OR ".join(f"({lv['when'].format(value=value)})" for lv in r["levels"])
    if r["scope"] == "country":
        source = "decision_alert_input AS a"
        keys = "a.country_iso3, a.year"
        where = f"{r['filter']} AND ({fires})" if r.get("filter") else fires
    else:
        source = "ml_model_registry AS m"
        keys = "CAST(NULL AS VARCHAR) AS country_iso3, m.trained_through AS year"
        where = f"m.is_champion AND ({fires})"
    return f"""    SELECT
        '{r["id"]}' AS rule_id,
        '{r["category"]}' AS category,
        {keys},
        CASE
{cases}
        END AS severity,
        {value} AS value
    FROM {source}
    WHERE {where}"""


def render_sql(rules: list[dict]) -> str:
    body = "\n\n    UNION ALL\n\n".join(_rule_sql(r) for r in rules)
    return f"""-- GENERATED from decisions/rules.yaml by `python -m decisions.build`. Do not edit by hand.
-- decision_alert: one row per fired rule, country and year, with its severity and value.
SELECT
    rule_id || ':' || COALESCE(country_iso3, 'ALL') || ':' || CAST(year AS VARCHAR) AS alert_id,
    *
FROM (
{body}
) AS fired
"""


def render_doc(rules: list[dict], books: dict) -> str:
    roles = {r["id"]: r for r in books["roles"]}
    lines = [
        "# Decision layer: alerts and playbooks",
        "",
        (
            "Generated from [`decisions/rules.yaml`](../decisions/rules.yaml) and "
            "[`decisions/playbooks.yaml`](../decisions/playbooks.yaml) by "
            "`python -m decisions.build` ([ADR 0012](adr/0012-decision-layer.md))."
        ),
        "",
        "## Rules",
        "",
        "| Rule | Category | Tests | High | Medium |",
        "|---|---|---|---|---|",
    ]
    for r in rules:
        lv = {x["severity"]: x["when"].format(value="value") for x in r["levels"]}
        tests = f"[`{r['metric']}`](metrics.md)" if "metric" in r else f"`{r['value']}`"
        lines.append(
            f"| `{r['id']}` {r['label']} | {r['category']} | {tests} | "
            f"`{lv.get('high', '-')}` | `{lv.get('medium', '-')}` |"
        )
    lines += ["", "## Roles", ""]
    lines += [f"- **{r['label']}** — {r['focus']}" for r in books["roles"]]
    plays = [p for ps in books["plays"].values() for p in ps.values()]
    public = sum(p["needs"] == "public" for p in plays)
    lines += [
        "",
        (
            f"{len(plays)} plays: {public} can be built from the public data in this repo; "
            f"{len(plays) - public} need the company's own data (`needs: client`)."
        ),
    ]
    for r in rules:
        plays = books["plays"].get(r["id"], {})
        if not plays:
            continue
        lines += [
            "",
            f"## When `{r['id']}` fires",
            "",
            "| Role | Business question | Data action | KPI | Horizon | P&L exposure | Data needed |",
            "|---|---|---|---|---|---|---|",
        ]
        for role_id, p in plays.items():
            lines.append(
                f"| {roles[role_id]['label']} | {p['question']} | {p['data']} | {p['kpi']} | "
                f"{p['horizon']} | {p['exposure']} | {p['needs']} |"
            )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    rules, books = load()
    outputs = {SQL_OUT: render_sql(rules), DOC_OUT: render_doc(rules, books)}
    stale = [p for p, text in outputs.items() if not p.exists() or p.read_text() != text]
    if args.check:
        for p in stale:
            print(
                f"stale: {p.relative_to(ROOT)} — run `python -m decisions.build`", file=sys.stderr
            )
        return 1 if stale else 0
    for p, text in outputs.items():
        p.write_text(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
