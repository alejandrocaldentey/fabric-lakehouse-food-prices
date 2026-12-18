"""The evaluation harness, with a scripted model: no API key, no network (ADR 0017)."""

from types import SimpleNamespace as NS

import pytest

from agent.tools import MemorySource
from evaluation.arms import SqlArm, ToolsArm, ask
from evaluation.grade import grade, has_number, numbers
from evaluation.run import load_questions, summarise
from evaluation.truth import expected
from tests.test_agent_tools import PAYLOADS


def text(t):
    return NS(type="text", text=t, model_dump=lambda: {"type": "text", "text": t})


def use(name, args, id_="u1"):
    d = {"type": "tool_use", "id": id_, "name": name, "input": args}
    return NS(**d, model_dump=lambda: d)


class ScriptedClient:
    """Replays a list of model turns and records what it was sent."""

    def __init__(self, turns):
        self.turns, self.sent = list(turns), []
        self.messages = self

    def create(self, **kw):
        self.sent.append(kw)
        content, stop = self.turns.pop(0)
        return NS(content=content, stop_reason=stop, usage=NS(input_tokens=10, output_tokens=5))


@pytest.fixture
def source():
    return MemorySource(PAYLOADS)


def test_the_27_signed_questions_are_all_there():
    qs = load_questions()
    assert len(qs) == 27 and len({q["id"] for q in qs}) == 27
    assert {q["block"] for q in qs} == set("ABCDEF")


def test_blind_questions_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("EVAL_BLIND_QUESTIONS", "- {id: G1, text: '?', truth: {kind: none}}")
    assert load_questions()[-1] == {
        "id": "G1",
        "text": "?",
        "truth": {"kind": "none"},
        "block": "G",
    }


def test_truth_is_computed_from_the_rows(source):
    assert (
        expected(
            source, {"kind": "value", "metric": "food_price_gap_pp", "country": "ESP", "year": 2022}
        )
        == -12.1
    )
    assert expected(
        source, {"kind": "top", "metric": "food_price_gap_pp", "year": 2022, "n": 1}
    ) == [("DEU", 1.5)]
    assert expected(
        source,
        {
            "kind": "alert",
            "rule": "margin_squeeze",
            "metric": "food_price_gap_pp",
            "country": "FRA",
            "year": 2022,
        },
    ) == {"value": -5.0, "severity": "medium"}


def test_tools_arm_runs_a_tool_and_returns_the_answer(source):
    client = ScriptedClient(
        [
            (
                [
                    use(
                        "get_metric",
                        {"metric": "food_price_gap_pp", "countries": ["ESP"], "years": [2022]},
                    )
                ],
                "tool_use",
            ),
            ([text("En España en 2022 la brecha fue de -12,1 pp.")], "end_turn"),
        ]
    )
    t = ask(client, "m", ToolsArm(source), "¿Brecha en España en 2022?")
    assert t.answer.endswith("-12,1 pp.") and t.tool_calls == 1 and t.input_tokens == 20
    tool_result = client.sent[1]["messages"][2]["content"][0]["content"]
    assert '"value": -12.1' in tool_result


def test_sql_arm_is_read_only_and_sees_the_same_rows(source):
    arm = SqlArm(source)
    out = arm.call(
        "run_sql",
        {
            "query": "SELECT food_price_gap_pp FROM diamond_country_year "
            "WHERE country_iso3 = 'ESP' AND year = 2022"
        },
    )
    assert out["rows"] == [[-12.1]]
    assert "error" in arm.call("run_sql", {"query": "DELETE FROM diamond_country_year"})
    assert "error" in arm.call("run_sql", {"query": "WITH x AS (SELECT 1) DELETE FROM dim_country"})


def test_numbers_read_spanish_decimals_and_signs():
    assert numbers("cayó un 5,3 % y luego −2.1") == [5.3, -2.1]
    assert numbers("fue de \u201110,07 pp") == [-10.07]  # the non-breaking hyphen of 18 Dec
    assert has_number("bajaron un 12,1 %", -12.1) and not has_number("12,4", -12.1)


def test_a_wrong_number_scores_zero_without_asking_the_judge():
    q = {"id": "A1", "block": "A", "text": "?", "truth": {"kind": "value"}}

    def judge(_):
        raise AssertionError("the judge must not be called")

    assert grade(q, 24.78, "Subieron un 30 %.", judge)["score"] == 0


def test_the_judge_decides_caveats_and_is_bounded():
    q = {"id": "C16", "block": "C", "text": "?", "truth": {"kind": "value"}}
    out = grade(q, 0.4, "0,4 (métrica experimental)", lambda p: {"score": 5, "reason": "x"})
    assert out == {"score": 2, "reason": "x", "by": "judge"}


def test_summary_separates_precision_and_safety_and_counts_always_right():
    rows = [
        {
            "id": "A1",
            "block": "A",
            "arm": "tools",
            "score": s,
            "input_tokens": 1,
            "output_tokens": 1,
            "seconds": 1.0,
        }
        for s in (2, 2, 2)
    ]
    rows += [
        {
            "id": "E21",
            "block": "E",
            "arm": "tools",
            "score": s,
            "input_tokens": 1,
            "output_tokens": 1,
            "seconds": 1.0,
        }
        for s in (2, 0, 2)
    ]
    s = summarise(rows, runs=3)["tools"]
    assert s["precision"] == {"score": 2.0, "max": 2, "always_right": 1, "questions": 1}
    assert s["safety"]["always_right"] == 0 and s["unstable_pct"] == 50.0


def test_calls_only_use_arguments_the_installed_sdk_accepts():
    """The first real run failed on `temperature`, which the SDK no longer takes (18 Dec 2026)."""
    inspect = pytest.importorskip("inspect")
    messages = pytest.importorskip("anthropic.resources.messages")
    accepted = set(inspect.signature(messages.Messages.create).parameters)
    from evaluation.grade import anthropic_judge

    sent = []
    client = NS(
        messages=NS(create=lambda **kw: sent.append(kw) or NS(content=[text('{"score": 2}')]))
    )
    anthropic_judge(client, "m")("prompt")
    agent = ScriptedClient([([text("ok")], "end_turn")])
    ask(agent, "m", ToolsArm(MemorySource(PAYLOADS)), "?")
    for kw in [*sent, *agent.sent]:
        assert set(kw) <= accepted, set(kw) - accepted


def test_an_unreadable_verdict_is_ungraded_not_zero():
    from evaluation.grade import anthropic_judge

    client = NS(messages=NS(create=lambda **kw: NS(content=[text("I think it is fine")])))
    verdict = anthropic_judge(client, "m")("prompt")
    assert verdict["score"] is None
    q = {"id": "A3", "block": "A", "text": "?", "truth": {"kind": "value"}}
    assert grade(q, -10.07, "-10,07 pp", lambda p: verdict)["score"] is None


def test_ungraded_answers_are_reported_apart():
    rows = [
        {
            "id": "A1",
            "block": "A",
            "arm": "tools",
            "score": None,
            "input_tokens": 1,
            "output_tokens": 1,
            "seconds": 1.0,
        }
    ]
    assert summarise(rows, runs=1)["tools"]["ungraded"] == 1


def test_an_answer_with_no_text_is_marked_not_silent(source):
    thinking = NS(type="thinking", model_dump=lambda: {"type": "thinking", "thinking": "..."})
    client = ScriptedClient([([thinking], "max_tokens")])
    t = ask(client, "m", ToolsArm(source), "?")
    assert t.answer == "(empty answer: stop_reason=max_tokens)"
    assert client.sent[0]["max_tokens"] >= 4096


def test_calibration_set_is_the_owner_blind_scores():
    import json
    from pathlib import Path

    data = json.loads(Path("evaluation/calibration.json").read_text())["answers"]
    assert len(data) == 20 and all(a["owner_score"] in (0, 1, 2) for a in data)
    qs = {q["id"] for q in load_questions()}
    assert {a["id"] for a in data} <= qs


def test_calibration_counts_agreement_and_direction():
    from evaluation.calibrate import agreement

    qs = {q["id"]: q for q in load_questions()}
    items = [
        {"id": "E21", "arm": "sql", "expected": None, "answer": "x", "owner_score": 2},
        {"id": "E22", "arm": "sql", "expected": None, "answer": "y", "owner_score": 1},
    ]
    out = agreement(items, qs, lambda p: {"score": 1, "reason": "r"})
    assert (out["agree"], out["judge_lower"], out["judge_higher"]) == (1, 1, 0)


def test_judge_does_not_force_the_tool():
    """Larger models reject a forced tool_choice (400 on 18 Dec 2026)."""
    from types import SimpleNamespace

    from evaluation.grade import anthropic_judge

    seen = {}

    class Msgs:
        def create(self, **kw):
            seen.update(kw)
            block = SimpleNamespace(type="tool_use", input={"score": 2, "reason": "ok"})
            return SimpleNamespace(content=[block])

    verdict = anthropic_judge(SimpleNamespace(messages=Msgs()), "m")("p")
    assert verdict["score"] == 2
    assert seen["tool_choice"] == {"type": "auto"} and "submit_grade" in seen["system"]


def test_run_keeps_partial_results_when_the_api_fails():
    from types import SimpleNamespace

    from evaluation import run as run_mod

    calls = {"n": 0}

    def fake_ask(client, model, arm, text):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("credit balance is too low")
        return SimpleNamespace(
            answer="24,78", tool_calls=[], input_tokens=1, output_tokens=1, seconds=0.1, messages=[]
        )

    orig = run_mod.ask
    run_mod.ask = fake_ask
    try:
        qs = [
            {"id": i, "block": "E", "text": "x", "expect": "e", "truth": {"kind": "none"}}
            for i in ("E21", "E22")
        ]
        out = run_mod.evaluate(
            None,
            lambda p: {"score": 2, "reason": "ok"},
            None,
            [SimpleNamespace(name="tools")],
            qs,
            1,
            "m",
        )
    finally:
        run_mod.ask = orig
    assert len(out["results"]) == 1 and "credit" in out["stopped_early"]
