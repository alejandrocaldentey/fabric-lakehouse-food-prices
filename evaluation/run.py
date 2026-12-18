"""Run the signed questions through both arms, grade them and write a report (ADR 0017).

    ANTHROPIC_API_KEY=... SUPABASE_URL=... SUPABASE_ANON_KEY=... \
        python -m evaluation.run --runs 3 --out evaluation/results

Run by hand (workflow `eval`), monthly. The API key has a 10 EUR monthly spending cap.
"""

from __future__ import annotations

import argparse
import json
import os
from datetime import UTC, datetime
from pathlib import Path

import yaml

from agent.tools import RestSource
from evaluation.arms import SqlArm, ToolsArm, ask
from evaluation.grade import PRECISION, SAFETY, anthropic_judge, grade
from evaluation.truth import expected

HERE = Path(__file__).parent
MAX_SCORE = 2


def load_questions(limit: int | None = None) -> list[dict]:
    questions = yaml.safe_load((HERE / "questions.yaml").read_text())["questions"]
    blind = os.environ.get("EVAL_BLIND_QUESTIONS")  # block G, kept out of the repo
    if blind:
        questions += [q | {"block": "G"} for q in yaml.safe_load(blind)]
    return questions[:limit] if limit else questions


def evaluate(client, judge, source, arms, questions, runs: int, model: str) -> dict:
    """Stops at the first API error and keeps what it has.

    On 18 Dec 2026 a run lost every answer when the credit ran out half way.
    """
    results, stopped = [], None
    for q in questions:
        exp = expected(source, q["truth"]) if q.get("truth") else None
        for arm in arms:
            for i in range(runs):
                if stopped:
                    break
                try:
                    t = ask(client, model, arm, q["text"])
                    g = grade(q, exp, t.answer, judge)
                except Exception as exc:  # noqa: BLE001 - any API failure ends the run, kept
                    stopped = f"{q['id']} {arm.name} run {i + 1}: {type(exc).__name__}: {exc}"[:500]
                    break
                print(f"{q['id']} {arm.name} run {i + 1}: {g['score']}", flush=True)
                results.append(
                    {
                        "id": q["id"],
                        "block": q["block"],
                        "arm": arm.name,
                        "run": i + 1,
                        "expected": exp,
                        "answer": t.answer,
                        "score": g["score"],
                        "reason": g["reason"],
                        "graded_by": g["by"],
                        "tool_calls": t.tool_calls,
                        "input_tokens": t.input_tokens,
                        "output_tokens": t.output_tokens,
                        "seconds": t.seconds,
                        "transcript": t.messages,
                    }
                )
    return {"results": results, "summary": summarise(results, runs), "stopped_early": stopped}


def summarise(results: list[dict], runs: int) -> dict:
    out = {}
    for arm in sorted({r["arm"] for r in results}):
        rs = [r for r in results if r["arm"] == arm]
        ungraded = sum(r["score"] is None for r in rs)
        by_q: dict[str, list[int]] = {}
        for r in rs:  # an ungraded answer counts as not right, and is reported apart
            by_q.setdefault(r["id"], []).append(r["score"] or 0)
        blocks = {r["id"]: r["block"] for r in rs}

        def score(group: set[str], by_q=by_q, blocks=blocks) -> dict:
            ids = [q for q in by_q if blocks[q] in group]
            per_run = sum(sum(by_q[q]) for q in ids) / runs
            return {
                "score": round(per_run, 1),
                "max": MAX_SCORE * len(ids),
                "always_right": sum(all(s == MAX_SCORE for s in by_q[q]) for q in ids),
                "questions": len(ids),
            }

        out[arm] = {
            "precision": score(PRECISION),
            "safety": score(SAFETY),
            "blind": score({"G"}),
            "ungraded": ungraded,
            "unstable_pct": round(100 * sum(len(set(v)) > 1 for v in by_q.values()) / len(by_q), 1),
            "tokens": sum(r["input_tokens"] + r["output_tokens"] for r in rs),
            "avg_seconds": round(sum(r["seconds"] for r in rs) / len(rs), 1),
        }
    return out


def report(summary: dict, meta: dict) -> str:
    lines = [
        f"# Evaluation {meta['date']}",
        "",
        (
            f"Model `{meta['model']}`, judge `{meta['judge']}`, {meta['runs']} runs per question. "
            "A question counts as *always right* only if it scores 2 in every run."
        ),
        "",
        (
            "| Arm | Precision | Always right | Safety | Always right | Unstable | Ungraded "
            "| Tokens | s/answer |"
        ),
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for arm, s in summary.items():
        p, f = s["precision"], s["safety"]
        lines.append(
            f"| {arm} | {p['score']}/{p['max']} | {p['always_right']}/{p['questions']} "
            f"| {f['score']}/{f['max']} | {f['always_right']}/{f['questions']} "
            f"| {s['unstable_pct']}% | {s['ungraded']} | {s['tokens']:,} | {s['avg_seconds']} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    import anthropic

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--limit", type=int, default=None, help="first N questions (smoke test)")
    ap.add_argument("--arms", default="tools,sql")
    ap.add_argument("--model", default=os.environ.get("EVAL_MODEL", "claude-sonnet-5-5"))
    ap.add_argument("--judge-model", default=os.environ.get("EVAL_JUDGE", "claude-opus-5-5"))
    ap.add_argument("--out", type=Path, default=HERE / "results")
    args = ap.parse_args(argv)

    source = RestSource(os.environ["SUPABASE_URL"], os.environ["SUPABASE_ANON_KEY"])
    client = anthropic.Anthropic()
    arms = [{"tools": ToolsArm, "sql": SqlArm}[a](source) for a in args.arms.split(",")]
    questions = load_questions(args.limit)
    run = evaluate(
        client,
        anthropic_judge(client, args.judge_model),
        source,
        arms,
        questions,
        args.runs,
        args.model,
    )
    meta = {
        "date": datetime.now(UTC).strftime("%Y-%m-%d"),
        "model": args.model,
        "judge": args.judge_model,
        "runs": args.runs,
        "questions": len(questions),
    }
    args.out.mkdir(parents=True, exist_ok=True)
    stem = args.out / meta["date"]
    stem.with_suffix(".json").write_text(json.dumps(meta | run, ensure_ascii=False, indent=1))
    text = report(run["summary"], meta)
    if run["stopped_early"]:
        text += f"\n**Stopped early, partial results:** {run['stopped_early']}\n"
    stem.with_suffix(".md").write_text(text)
    print(text)
    if summary_file := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary_file, "a") as fh:
            fh.write(text)
    return 1 if run["stopped_early"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
