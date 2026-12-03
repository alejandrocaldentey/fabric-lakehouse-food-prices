import yaml

from decisions import facts
from transform import run_local


def test_every_number_in_a_play_is_a_registered_fact_or_definition():
    allowed = facts.registered_numbers() | set(facts.definitions())
    assert facts.quoted_numbers() <= allowed, facts.quoted_numbers() - allowed


def test_every_registered_fact_is_actually_quoted():
    text = yaml.safe_dump(yaml.safe_load(facts.PLAYBOOKS.read_text()))
    for fid, f in facts.load().items():
        assert f["text"].split()[0] in text, fid


def test_fact_queries_run_on_the_real_schema():
    con = run_local.build([], [])  # empty build: every table exists, no rows
    values = facts.compute(con)
    assert set(values) == set(facts.load())


def test_values_within_tolerance_pass_and_drift_fails():
    loaded = facts.load()
    ok = {fid: f["quoted"] for fid, f in loaded.items()}
    assert facts.check(ok, loaded) == []
    fid = "farm_gate_next_smaller_pct"
    drifted = ok | {fid: loaded[fid]["quoted"] + loaded[fid]["tolerance"] + 1}
    [msg] = facts.check(drifted, loaded)
    assert fid in msg and "update the play" in msg
    [missing] = facts.check(ok | {fid: None}, loaded)
    assert "no value" in missing


def test_dry_run_needs_no_data(capsys):
    assert facts.main(["--dry-run"]) == 0
    assert "farm_gate_big_moves" in capsys.readouterr().out
