"""Check the judge against the owner's blind scores (evaluation/calibration.json).

    ANTHROPIC_API_KEY=... python -m evaluation.calibrate --judge-model claude-opus-5-5

Only the judge runs: the answers are the recorded ones, so a check costs cents. The judge is
trusted for a published score only if it agrees with the owner on most answers.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import yaml

from evaluation.grade import anthropic_judge, grade

HERE = Path(__file__).parent


def agreement(items: list[dict], questions: dict, judge) -> dict:
    rows = []
    for it in items:
        g = grade(questions[it["id"]], it["expected"], it["answer"], judge)
        rows.append(
            {
                "id": it["id"],
                "arm": it["arm"],
                "owner": it.get("owner_score_revised", it["owner_score"]),
                "judge": g["score"],
                "reason": g["reason"],
            }
        )
    same = sum(r["owner"] == r["judge"] for r in rows)
    return {
        "agree": same,
        "total": len(rows),
        "judge_lower": sum(r["judge"] is not None and r["judge"] < r["owner"] for r in rows),
        "judge_higher": sum(r["judge"] is not None and r["judge"] > r["owner"] for r in rows),
        "rows": rows,
    }


def main(argv: list[str] | None = None) -> int:
    import anthropic

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--judge-model", default=os.environ.get("EVAL_JUDGE", "claude-opus-5-5"))
    args = ap.parse_args(argv)
    questions = {
        q["id"]: q for q in yaml.safe_load((HERE / "questions.yaml").read_text())["questions"]
    }
    items = json.loads((HERE / "calibration.json").read_text())["answers"]
    out = agreement(items, questions, anthropic_judge(anthropic.Anthropic(), args.judge_model))
    lines = [
        f"# Judge calibration: `{args.judge_model}`",
        "",
        (
            f"Agrees with the owner on **{out['agree']} of {out['total']}** answers "
            f"(judge lower: {out['judge_lower']}, higher: {out['judge_higher']})."
        ),
        "",
        "| Question | Arm | Owner | Judge | Judge's reason |",
        "|---|---|---|---|---|",
    ]
    lines += [
        f"| {r['id']} | {r['arm']} | {r['owner']} | {r['judge']} | {r['reason'][:140]} |"
        for r in out["rows"]
        if r["owner"] != r["judge"]
    ]
    text = "\n".join(lines) + "\n"
    (HERE / "results").mkdir(exist_ok=True)
    (HERE / "results" / "calibration.md").write_text(text)
    (HERE / "results" / "calibration.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1)
    )
    print(text)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a") as fh:
            fh.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
