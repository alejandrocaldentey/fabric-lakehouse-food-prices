"""Recompute the figures quoted in the playbooks and check they still hold (item 46).

    python -m decisions.facts --dry-run   # list the facts and their SQL
    python -m decisions.facts             # build from live data, recompute, fail on drift

decisions/facts.yaml holds every number a play quotes, with the query that produces it and a
tolerance. publish.supabase runs `check` after each live build: a drift beyond tolerance fails
the job, so a claim like "77% of 148 cases" is updated instead of going quietly stale.
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
FACTS = ROOT / "decisions" / "facts.yaml"
PLAYBOOKS = ROOT / "decisions" / "playbooks.yaml"

# a number as it appears in prose: 148, 77%, 0.25, 1,234 — years and ranges are not facts
_NUMBER = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)(%?)(?![\w%]|\.\d)")
_NOT_FACTS = {"0", "1", "3", "6", "12"}  # horizons and month counts in the play metadata


def load(path: Path = FACTS) -> dict[str, dict]:
    return yaml.safe_load(path.read_text())["facts"]


def definitions(path: Path = FACTS) -> dict[str, str]:
    """Numbers that define something (a threshold, an interval, an index base), not claims."""
    return {str(k): v for k, v in yaml.safe_load(path.read_text())["definitions"].items()}


def compute(con, facts: dict[str, dict] | None = None) -> dict[str, float | None]:
    facts = facts or load()
    out = {}
    for fid, f in facts.items():
        row = con.execute(f["sql"]).fetchall()
        value = row[0][0] if row else None
        out[fid] = None if value is None else float(value)
    return out


def check(values: dict[str, float | None], facts: dict[str, dict] | None = None) -> list[str]:
    """One message per fact whose live value is missing or outside its tolerance."""
    facts = facts or load()
    problems = []
    for fid, f in facts.items():
        v = values.get(fid)
        if v is None:
            problems.append(f"{fid}: no value from the live build (quoted {f['text']!r})")
        elif abs(v - f["quoted"]) > f["tolerance"]:
            problems.append(
                f"{fid}: live value {v:.4g} is outside {f['quoted']} ± {f['tolerance']}; "
                f"update the play that quotes {f['text']!r} and decisions/facts.yaml"
            )
    return problems


def quoted_numbers(playbooks_path: Path = PLAYBOOKS) -> set[str]:
    """Every number in the text of a play (question, data, kpi)."""
    books = yaml.safe_load(playbooks_path.read_text())
    found = set()
    for plays in books["plays"].values():
        for play in plays.values():
            for key in ("question", "data", "kpi"):
                for num, pct in _NUMBER.findall(str(play.get(key, ""))):
                    if num not in _NOT_FACTS and not (
                        len(num) == 4 and num.startswith(("19", "20"))
                    ):
                        found.add(num + pct)
    return found


def registered_numbers(facts: dict[str, dict] | None = None) -> set[str]:
    out = set()
    for f in (facts or load()).values():
        out |= {n + p for n, p in _NUMBER.findall(f["text"])}
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="list the facts, compute nothing")
    args = parser.parse_args(argv)
    facts = load()
    if args.dry_run:
        for fid, f in facts.items():
            print(f"{fid}: quoted {f['text']!r} ± {f['tolerance']}\n{f['sql']}")
        return 0
    from transform import pipeline  # pragma: no cover - calls the live APIs

    values = compute(pipeline.run(), facts)  # pragma: no cover
    return report(values, facts)  # pragma: no cover


def report(values: dict[str, float | None], facts: dict[str, dict] | None = None) -> int:
    facts = facts or load()
    for fid, v in values.items():
        print(f"fact {fid}: live {v if v is None else round(v, 4)}, quoted {facts[fid]['text']!r}")
    problems = check(values, facts)
    for p in problems:
        print(f"FACT DRIFT {p}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
