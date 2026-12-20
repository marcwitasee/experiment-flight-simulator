"""Offline tests for the red team loop (no network, fake OpenAI-style client)."""

import json
import math
from types import SimpleNamespace

import pandas as pd
import pytest

from experiment_flight_sim import RoutingLog
from experiment_flight_sim.nexus import NexusClient
from experiment_flight_sim.redteam import (
    PROPOSE_MAX_TOKENS,
    PROPOSE_RETRY_NOTE,
    WRITE_MAX_TOKENS,
    WRITE_RETRY_NOTE,
    AttackIdea,
    AttackResult,
    RedTeamReport,
    already_tested_failures,
    attack_writing_timing,
    build_propose_messages,
    no_fix_note,
    parse_attacks,
    propose_attacks,
    run_red_team,
    watch_text,
)

SPEC = {
    "n_users": 1_000,
    "n_regions": 20,
    "days": 28,
    "baseline": 0.8 / 7.0,
    "true_effect": 0.03,
    "split": 0.5,
}

VALID_ATTACK = '''import numpy as np
import pandas as pd

INTENSITY_KEY = "treated_dilution"
GRAIN = "cluster"


def apply(data: pd.DataFrame, spec: dict, rng: np.random.Generator) -> pd.DataFrame:
    strength = float(spec.get(INTENSITY_KEY, 0.3))
    out = data.copy()
    if strength == 0.0:
        return out
    treated = out["treated"].to_numpy() == 1
    out.loc[treated, "rate"] *= 1.0 - strength
    return out
'''

# Passes the AST gate but changes the data even at intensity 0 (ignores spec).
BAD_ZERO_ATTACK = VALID_ATTACK.replace(
    "strength = float(spec.get(INTENSITY_KEY, 0.3))", "strength = 0.3"
)


def _dilution_attack(strength: float) -> str:
    """VALID_ATTACK with a different default intensity.

    The 0.3 default cuts the treated rate by 30% (about -1000% bias), past the
    300% plausibility limit, so it scores as "couldn't score". The happy path
    uses a moderate attack (a believable break) and a near-zero one (held).
    """
    return VALID_ATTACK.replace(
        "strength = float(spec.get(INTENSITY_KEY, 0.3))",
        f"strength = float(spec.get(INTENSITY_KEY, {strength}))",
    )


BROKE_ATTACK = _dilution_attack(0.06)
HELD_ATTACK = _dilution_attack(0.0005)


def _no_failure_grid(n_runs: int) -> pd.DataFrame:
    """Grid rows for the no-failure baseline (the 'none' column)."""
    return pd.DataFrame(
        [
            {
                "design": design,
                "failure": "none",
                "n_runs": n_runs,
                "true_effect": 0.03,
                "mean_estimate": 0.03,
                "bias_pct": 0.0,
                "false_positive_rate": 0.05,
                "power": 0.8,
                "ci_coverage": 0.95,
                "sd_estimate": 0.03,
                "runtime_s": 0.0,
                "note": "",
            }
            for design in ("user_level", "switchback")
        ]
    )

# Rejected by the AST gate.
BANNED_ATTACK = "import os\nINTENSITY_KEY = 'x'\ndef apply(data, spec, rng):\n    return data\n"


def _proposal(*attacks):
    return json.dumps({"attacks": list(attacks)})


def _idea(slug, mechanism="Couriers get slower as backlog grows.", key="backlog_days"):
    return {
        "slug": slug,
        "title": slug.replace("_", " ").title(),
        "mechanism": mechanism,
        "intensity_key": key,
        "default_intensity": 0.3,
        "brief": "Reduce the treated rate when the backlog is long.",
        "how_to_detect": "Check whether treated orders fall as the backlog grows.",
    }


def _fenced(code):
    return f"Here is the module:\n```python\n{code}\n```"


class _FakeResponse:
    def __init__(self, content: str, model: str = "fast-model") -> None:
        self.model = model
        self.text = content
        self.choices = [SimpleNamespace(message=SimpleNamespace(content=content))]
        self.usage = SimpleNamespace(prompt_tokens=10, completion_tokens=20, total_tokens=30)


class _ScriptedNexus:
    """Fake NexusClient whose reply depends on the step kind and call count."""

    def __init__(self, propose_reply, writer_replies, *, raising=None):
        self.propose_reply = propose_reply
        self.writer_replies = (
            writer_replies if callable(writer_replies) else list(writer_replies)
        )
        self.raising = raising
        self.calls: list[dict] = []
        self._writer_index = 0
        self._by_slug: dict[str, int] = {}

    def complete(self, messages, *, log=None, step="agent", **kwargs):
        self.calls.append({"step": step, "messages": messages})
        if self.raising is not None:
            raise self.raising
        if "red team of an experiment-design simulator" in messages[0]["content"]:
            return _FakeResponse(self.propose_reply)
        slug = step.split()[-1]
        index = self._by_slug.get(slug, 0)
        self._by_slug[slug] = index + 1
        if callable(self.writer_replies):
            reply = self.writer_replies(slug, index)
        else:
            reply = self.writer_replies[min(index, len(self.writer_replies) - 1)]
        return _FakeResponse(reply)


def _nexus(propose_reply, writer_replies, **kwargs):
    return _ScriptedNexus(propose_reply, writer_replies, **kwargs)


def _log_nexus(propose_reply, writer_replies):
    """Real NexusClient over a scripted OpenAI-style client, so calls are logged."""
    scripted = _nexus(propose_reply, writer_replies)

    def _create(**kwargs):
        messages = kwargs["messages"]
        scripted.calls.append({"step": kwargs.get("model"), "messages": messages})
        if "red team of an experiment-design simulator" in messages[0]["content"]:
            content = scripted.propose_reply
        else:
            user = messages[-1]["content"]
            slug = json.loads(user.split("\n\n")[0])["attack"]["slug"]
            index = scripted._by_slug.get(slug, 0)
            scripted._by_slug[slug] = index + 1
            content = scripted.writer_replies[min(index, len(scripted.writer_replies) - 1)]
        return _FakeResponse(content, model="served-model")

    client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=_create))
    )
    return NexusClient("fw-test", client=client), scripted


class _QueueOpenAI:
    """OpenAI-style fake that serves queued (content, finish_reason, cut) replies."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        content, finish_reason, cut = self.replies.pop(0)
        max_tokens = kwargs["max_tokens"]
        completion = max_tokens if cut else 50
        return SimpleNamespace(
            model="served-model",
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=content),
                    finish_reason=finish_reason,
                )
            ],
            usage=SimpleNamespace(
                prompt_tokens=100,
                completion_tokens=completion,
                total_tokens=100 + completion,
            ),
        )


def _queue_nexus(replies):
    queue = _QueueOpenAI(replies)
    client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=queue.create))
    )
    return NexusClient("fw-test", client=client), queue


# ------------------------------------------------------------------ propose
def test_propose_prompt_lists_tested_failures_and_plan_context():
    messages = build_propose_messages(
        SPEC,
        "switchback",
        ["user_level", "switchback"],
        ["carryover", "peeking", "spillover", "srm"],
        plan_context={"rationale": {"failures_included": {"spillover": "shared couriers"}},
                      "notes": ["7-day blocks under carryover"]},
    )
    system = messages[0]["content"]
    payload = json.loads(messages[1]["content"])
    assert "spillover" in system and "carryover" in system and "peeking" in system
    assert "srm" in system
    assert payload["already_tested_failures"] == ["carryover", "peeking", "spillover", "srm"]
    assert payload["plan_context"]["notes"] == ["7-day blocks under carryover"]
    assert payload["recommended_design"] == "switchback"


def test_propose_prompt_works_without_plan_context():
    messages = build_propose_messages(SPEC, "user_level", ["user_level"], ["spillover"])
    payload = json.loads(messages[1]["content"])
    assert "plan_context" not in payload


def test_already_tested_failures_includes_results_column():
    results = pd.DataFrame([{"design": "user_level", "failure": "custom_attack"}])
    tested = already_tested_failures(results)
    assert {"spillover", "peeking", "carryover", "srm", "custom_attack"} <= set(tested)
    assert "none" not in tested
    assert "novelty" not in tested  # cut from the grid; still open as an attack


def test_parse_attacks_rejects_library_duplicates_and_bad_schema():
    payload = {
        "attacks": [
            _idea("spillover", "Treated users affect control users."),
            _idea("sample_ratio_mismatch", "Some users vanish.", key="srm_loss"),
            _idea("regional_dropout", "A region's logging pipeline fails.", key="carryover"),
            _idea("courier_backlog", "Couriers slow down, treated rate falls.", key="backlog_days"),
            _idea("courier_backlog", "Duplicate slug.", key="other_key"),
            _idea("123bad", "Invalid slug.", key="k"),
            _idea("reserved_key", "Clashes with a spec key.", key="baseline"),
            {"slug": "missing_fields"},
        ]
    }
    ideas, rejected = parse_attacks(payload)
    assert [idea.slug for idea in ideas] == ["courier_backlog"]
    reasons = " | ".join(item["reason"] for item in rejected)
    assert "library failure" in reasons
    assert "duplicate slug" in reasons
    assert "reserved spec key" in reasons


# ------------------------------------------------- token-cap / prose retries
def test_propose_cut_off_retries_with_doubled_budget_and_logs_retry():
    proposal = _proposal(_idea("courier_backlog"))
    nexus, queue = _queue_nexus(
        [
            ('{"attacks": [', "length", True),
            (proposal, "stop", False),
            (_fenced(VALID_ATTACK), "stop", False),
        ]
    )
    log = RoutingLog()
    report = run_red_team(
        SPEC, "user_level", ["user_level"], None, nexus=nexus, log=log, n_runs=5
    )
    assert report.status == "ok"
    assert [record.step for record in log.records] == [
        "Red team: propose",
        "Red team: propose (retry)",
        "Red team: write courier_backlog",
    ]
    assert queue.calls[1]["max_tokens"] == 2 * PROPOSE_MAX_TOKENS
    # Cut-off retry doubles the budget; propose keeps the same messages.
    assert queue.calls[1]["messages"] == queue.calls[0]["messages"]
    retry_record = log.records[1]
    assert retry_record.total_tokens == 150  # retry's own tokens and seconds
    assert retry_record.seconds >= 0


def test_propose_cut_off_detected_from_completion_tokens():
    # finish_reason is "stop", but completion_tokens hit the cap.
    proposal = _proposal(_idea("courier_backlog"))
    nexus, queue = _queue_nexus(
        [
            ("not json at all", "stop", True),
            (proposal, "stop", False),
            (_fenced(VALID_ATTACK), "stop", False),
        ]
    )
    report = run_red_team(SPEC, "user_level", ["user_level"], None, nexus=nexus, n_runs=5)
    assert report.status == "ok"
    assert queue.calls[1]["max_tokens"] == 2 * PROPOSE_MAX_TOKENS
    assert queue.calls[1]["messages"] == queue.calls[0]["messages"]


def test_propose_prose_retries_with_corrective_note():
    proposal = _proposal(_idea("courier_backlog"))
    nexus, queue = _queue_nexus(
        [
            ("I cannot help with that.", "stop", False),
            (proposal, "stop", False),
            (_fenced(VALID_ATTACK), "stop", False),
        ]
    )
    log = RoutingLog()
    report = run_red_team(
        SPEC, "user_level", ["user_level"], None, nexus=nexus, log=log, n_runs=5
    )
    assert report.status == "ok"
    assert queue.calls[1]["max_tokens"] == PROPOSE_MAX_TOKENS
    assert queue.calls[1]["messages"][:-1] == queue.calls[0]["messages"]
    assert queue.calls[1]["messages"][-1] == {
        "role": "user",
        "content": PROPOSE_RETRY_NOTE,
    }
    assert [record.step for record in log.records][:2] == [
        "Red team: propose",
        "Red team: propose (retry)",
    ]


def test_propose_retry_also_bad_reports_unavailable():
    nexus, queue = _queue_nexus(
        [("no json", "stop", False), ("still no json", "stop", False)]
    )
    log = RoutingLog()
    report = run_red_team(
        SPEC, "user_level", ["user_level"], None, nexus=nexus, log=log
    )
    assert report.status == "unavailable"
    assert "no JSON object" in report.reason
    assert len(queue.calls) == 2
    assert [record.step for record in log.records] == [
        "Red team: propose",
        "Red team: propose (retry)",
    ]


def test_writer_cut_off_retries_with_doubled_budget():
    proposal = _proposal(_idea("courier_backlog"))
    nexus, queue = _queue_nexus(
        [
            (proposal, "stop", False),
            ("```python\nimport numpy as np\n", "length", True),
            (_fenced(VALID_ATTACK), "stop", False),
        ]
    )
    log = RoutingLog()
    report = run_red_team(
        SPEC, "user_level", ["user_level"], None, nexus=nexus, log=log, n_runs=5
    )
    attack = report.attacks[0]
    assert attack.status == "valid"
    assert attack.attempts == 1  # the token-cap retry is not a validation retry
    assert queue.calls[2]["max_tokens"] == 2 * WRITE_MAX_TOKENS
    # Writer cut-off retry resets to a short fresh prompt (no long thread).
    retry_messages = queue.calls[2]["messages"]
    assert len(retry_messages) == 1 and retry_messages[0]["role"] == "user"
    assert retry_messages[0]["content"].startswith("Write a very short Python module")
    assert "Courier Backlog" in retry_messages[0]["content"]
    assert [record.step for record in log.records] == [
        "Red team: propose",
        "Red team: write courier_backlog",
        "Red team: write courier_backlog (retry)",
    ]


def test_writer_prose_retries_with_corrective_note():
    proposal = _proposal(_idea("courier_backlog"))
    nexus, queue = _queue_nexus(
        [
            (proposal, "stop", False),
            ("Here is what I would write: ...", "stop", False),
            (_fenced(VALID_ATTACK), "stop", False),
        ]
    )
    report = run_red_team(SPEC, "user_level", ["user_level"], None, nexus=nexus, n_runs=5)
    assert report.attacks[0].status == "valid"
    assert queue.calls[2]["max_tokens"] == WRITE_MAX_TOKENS
    assert queue.calls[2]["messages"][:-1] == queue.calls[1]["messages"]
    assert queue.calls[2]["messages"][-1] == {
        "role": "user",
        "content": WRITE_RETRY_NOTE,
    }


def test_writer_retry_also_bad_is_rejected():
    proposal = _proposal(_idea("courier_backlog"))
    nexus, queue = _queue_nexus(
        [
            (proposal, "stop", False),
            ("no code here", "stop", False),
            ("still no code", "stop", False),
        ]
    )
    report = run_red_team(
        SPEC, "user_level", ["user_level"], None, nexus=nexus, n_runs=5, max_retries=0
    )
    attack = report.attacks[0]
    assert attack.status == "rejected"
    assert "code block" in attack.error
    assert len(queue.calls) == 3


# --------------------------------------------------------------- main loop
def test_happy_path_validates_scores_and_ranks():
    stockout = _idea("warehouse_stockout", "Stock runs out mid-block.", "stockout")
    replies = {
        "courier_backlog": _fenced(BROKE_ATTACK),
        "warehouse_stockout": _fenced(HELD_ATTACK),
    }
    nexus = _nexus(
        _proposal(_idea("courier_backlog"), stockout),
        lambda slug, index: replies[slug],
    )
    log = RoutingLog()
    n_runs = 12
    report = run_red_team(
        SPEC,
        "switchback",
        ["user_level", "switchback"],
        _no_failure_grid(n_runs),
        nexus=nexus,
        log=log,
        n_runs=n_runs,
    )
    assert report.status == "ok"
    assert [a.status for a in report.attacks] == ["valid", "valid"]
    assert all(a.attempts == 1 for a in report.attacks)
    metrics = report.metrics()
    assert set(metrics["design"]) == {"user_level", "switchback"}
    assert len(metrics) == 4
    assert metrics["sd_estimate"].notna().all()
    assert {row["design"] for row in report.baseline_rows} == {"user_level", "switchback"}
    ranked = report.ranked()
    # Recommended design only, real verdicts: the moderate attack breaks it
    # (numeric damage), the near-zero attack holds (damage 0.0).
    assert list(ranked["attack"]) == ["courier_backlog", "warehouse_stockout"]
    assert list(ranked["design"]) == ["switchback", "switchback"]
    assert list(ranked["verdict"]) == ["broke", "held"]
    assert list(ranked["breaks_recommended"]) == [True, False]
    assert "underestimates the lift by about" in ranked["reason"].iloc[0]
    assert ranked["reason"].iloc[1] == "held up"
    broke_damage, held_damage = ranked["damage"]
    assert not math.isnan(broke_damage) and broke_damage > 0
    assert held_damage == 0.0
    # No NaN left, so the ordering comparison is safe as-is.
    assert list(ranked["damage"]) == sorted(ranked["damage"], reverse=True)
    # Propose + one write per attack; every call went through the routing log.
    steps = [call["step"] for call in nexus.calls]
    assert steps[0] == "Red team: propose"
    assert sorted(steps[1:]) == [
        "Red team: write courier_backlog",
        "Red team: write warehouse_stockout",
    ]


def test_retry_sends_validation_error_back_and_accepts_fix():
    def replies(slug, index):
        return _fenced(BAD_ZERO_ATTACK if index == 0 else VALID_ATTACK)

    nexus = _nexus(_proposal(_idea("courier_backlog")), replies)
    report = run_red_team(
        SPEC, "user_level", ["user_level"], None, nexus=nexus, n_runs=5, max_retries=2
    )
    attack = report.attacks[0]
    assert attack.status == "valid"
    assert attack.attempts == 2
    assert [call["step"] for call in nexus.calls] == [
        "Red team: propose",
        "Red team: write courier_backlog",
        "Red team: retry courier_backlog",
    ]
    retry_prompt = nexus.calls[-1]["messages"][-1]["content"]
    assert "no_op_at_zero" in retry_prompt
    assert "failed the validation gate" in retry_prompt


def test_retry_cap_rejects_and_stops_calling():
    nexus = _nexus(_proposal(_idea("courier_backlog")), [_fenced(BANNED_ATTACK)])
    report = run_red_team(
        SPEC, "user_level", ["user_level"], None, nexus=nexus, n_runs=5, max_retries=1
    )
    attack = report.attacks[0]
    assert attack.status == "rejected"
    assert attack.attempts == 2
    assert "not allowed" in attack.error
    assert len(nexus.calls) == 3  # propose + 2 attempts
    assert report.ranked().empty


def test_writer_call_failure_is_retried_with_the_error():
    class _FlakyNexus(_ScriptedNexus):
        def complete(self, messages, *, log=None, step="agent", **kwargs):
            self.calls.append({"step": step, "messages": messages})
            if "red team of an experiment-design simulator" in messages[0]["content"]:
                return _FakeResponse(self.propose_reply)
            if step.startswith("Red team: write"):
                raise RuntimeError("request timed out")
            return _FakeResponse(_fenced(VALID_ATTACK))

    nexus = _FlakyNexus(_proposal(_idea("courier_backlog")), [])
    report = run_red_team(
        SPEC, "user_level", ["user_level"], None, nexus=nexus, n_runs=5, max_retries=2
    )
    attack = report.attacks[0]
    assert attack.status == "valid"
    assert attack.attempts == 2
    assert "request timed out" in nexus.calls[-1]["messages"][-1]["content"]


def test_no_op_attack_is_retried_with_moves_results_error():
    noop = (
        "import pandas as pd\n"
        "INTENSITY_KEY = 'noop'\n"
        "def apply(data, spec, rng):\n"
        "    return data.copy()\n"
    )
    nexus = _nexus(
        _proposal(_idea("courier_backlog")), [_fenced(noop), _fenced(VALID_ATTACK)]
    )
    report = run_red_team(
        SPEC, "user_level", ["user_level"], None, nexus=nexus, n_runs=5, max_retries=1
    )
    attack = report.attacks[0]
    assert attack.status == "valid"
    assert attack.attempts == 2
    assert "moves_results" in nexus.calls[-1]["messages"][-1]["content"]


def test_module_top_level_crash_is_retried():
    crash = "raise RuntimeError('boom at import')\n"
    nexus = _nexus(
        _proposal(_idea("courier_backlog")), [_fenced(crash), _fenced(VALID_ATTACK)]
    )
    report = run_red_team(
        SPEC, "user_level", ["user_level"], None, nexus=nexus, n_runs=5, max_retries=1
    )
    attack = report.attacks[0]
    assert attack.status == "valid"
    assert attack.attempts == 2
    retry_prompt = nexus.calls[-1]["messages"][-1]["content"]
    assert "module failed while loading" in retry_prompt
    assert "boom at import" in retry_prompt


def test_no_model_is_unavailable_with_no_attacks():
    report = run_red_team(SPEC, "switchback", ["switchback"], None, nexus=None)
    assert report.status == "unavailable"
    assert "no model available" in report.reason
    assert report.attacks == [] and report.ideas == []
    assert report.metrics().empty
    assert report.ranked().empty


def test_propose_failure_is_unavailable_with_no_attacks():
    nexus = _nexus("{}", [_fenced(VALID_ATTACK)], raising=RuntimeError("nexus down"))
    report = run_red_team(SPEC, "switchback", ["switchback"], None, nexus=nexus)
    assert report.status == "unavailable"
    assert "nexus down" in report.reason
    assert report.attacks == []


def test_proposals_that_only_duplicate_library_are_unavailable():
    nexus = _nexus(
        _proposal(_idea("spillover", "Treated users leak into control.")),
        [_fenced(VALID_ATTACK)],
    )
    report = run_red_team(SPEC, "switchback", ["switchback"], None, nexus=nexus)
    assert report.status == "unavailable"
    assert "no usable attacks" in report.reason
    assert report.rejected_ideas and "library failure" in report.rejected_ideas[0]["reason"]
    # One retry with a corrective note, then stop (no writer calls).
    assert [call["step"] for call in nexus.calls] == [
        "Red team: propose",
        "Red team: propose (retry)",
    ]


def test_propose_retries_once_when_no_usable_attacks_then_succeeds():
    class _TwoProposals:
        def __init__(self):
            self.calls = []
            self.proposals = [
                _proposal(_idea("spillover_like", "Users in one city affect another.", "x")),
                _proposal(_idea("courier_backlog")),
            ]

        def complete(self, messages, *, log=None, step="agent", **kwargs):
            self.calls.append({"step": step, "messages": messages})
            if step.startswith("Red team: propose"):
                return _FakeResponse(self.proposals.pop(0))
            return _FakeResponse(_fenced(VALID_ATTACK))

    nexus = _TwoProposals()
    report = run_red_team(SPEC, "user_level", ["user_level"], None, nexus=nexus, n_runs=5)
    assert report.status == "ok"
    assert [idea.slug for idea in report.ideas] == ["courier_backlog"]
    assert [call["step"] for call in nexus.calls] == [
        "Red team: propose",
        "Red team: propose (retry)",
        "Red team: write courier_backlog",
    ]
    retry_prompt = nexus.calls[1]["messages"][-1]["content"]
    assert "None of those attacks were usable" in retry_prompt


def test_placeholder_designs_are_skipped_and_noted(monkeypatch):
    from experiment_flight_sim import simulation

    # All four designs are real now; simulate a missing plug-in to keep the
    # skip-and-note path covered.
    monkeypatch.delitem(simulation.REAL_DESIGNS, "cuped")
    nexus = _nexus(_proposal(_idea("courier_backlog")), [_fenced(VALID_ATTACK)])
    report = run_red_team(
        SPEC,
        "switchback",
        ["user_level", "switchback", "geo", "cuped"],
        None,
        nexus=nexus,
        n_runs=5,
    )
    assert report.skipped_designs == ["cuped"]
    assert set(report.metrics()["design"]) == {"user_level", "switchback", "geo"}


def test_all_real_designs_including_cuped_run_in_red_team():
    nexus = _nexus(_proposal(_idea("courier_backlog")), [_fenced(VALID_ATTACK)])
    report = run_red_team(
        SPEC,
        "switchback",
        ["user_level", "switchback", "geo", "cuped"],
        None,
        nexus=nexus,
        n_runs=5,
    )
    assert report.skipped_designs == []
    assert set(report.metrics()["design"]) == {"user_level", "switchback", "geo", "cuped"}


def test_routing_log_records_model_seconds_and_tokens():
    client, _ = _log_nexus(_proposal(_idea("courier_backlog")), [_fenced(VALID_ATTACK)])
    log = RoutingLog()
    report = run_red_team(SPEC, "user_level", ["user_level"], None, nexus=client, log=log, n_runs=5)
    assert report.status == "ok"
    frame = log.to_dataframe()
    assert list(frame["step"]) == ["Red team: propose", "Red team: write courier_backlog"]
    assert set(frame["model"]) == {"served-model"}
    assert (frame["total_tokens"] == 30).all()
    assert (frame["seconds"] >= 0).all()
    assert (frame["status"] == "ok").all()


def test_attack_writing_timing_groups_writer_calls_by_served_model():
    log = RoutingLog()
    usage = {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150}
    log.record("Red team: propose", "strong-model", 4.0, usage={"prompt_tokens": 500})
    log.record("Red team: write a", "fast-a", 2.0, usage=usage)
    log.record("Red team: write b", "fast-a", 3.0, usage=usage)
    log.record("Red team: retry c", "fast-b", 1.5, usage={"total_tokens": 80})
    log.record("Red team: write d", "fast-b", 0.5, usage={"total_tokens": 20})

    timing = attack_writing_timing(log)
    assert list(timing.columns) == [
        "model", "calls", "seconds", "mean_seconds",
        "prompt_tokens", "completion_tokens", "total_tokens",
    ]
    # The propose step is not an attack-writing call.
    assert list(timing["model"]) == ["fast-a", "fast-b"]
    fast_a = timing.iloc[0]
    assert fast_a["calls"] == 2
    assert fast_a["seconds"] == 5.0
    assert fast_a["mean_seconds"] == 2.5
    assert fast_a["total_tokens"] == 300
    fast_b = timing.iloc[1]
    assert fast_b["calls"] == 2
    assert fast_b["seconds"] == 2.0
    assert fast_b["total_tokens"] == 100


def test_attack_writing_timing_empty_without_log_or_writer_calls():
    assert attack_writing_timing(None).empty
    log = RoutingLog()
    log.record("Red team: propose", "strong-model", 1.0)
    assert attack_writing_timing(log).empty


def test_ranking_is_deterministic_and_accepts_custom_score():
    def run():
        nexus = _nexus(_proposal(_idea("courier_backlog")), [_fenced(VALID_ATTACK)])
        return run_red_team(SPEC, "user_level", ["user_level", "switchback"], None,
                            nexus=nexus, n_runs=5, seed=7)

    first, second = run().metrics(), run().metrics()
    pd.testing.assert_frame_equal(first.drop(columns="runtime_s"), second.drop(columns="runtime_s"))

    report = run()
    custom = report.ranked(score_fn=lambda metrics: 2.5)
    assert (custom["damage"] == 2.5).all()


# ------------------------------------------------------------ plain language
def test_plain_status_for_broken_held_up_and_failed_attacks():
    from experiment_flight_sim.redteam import (
        AttackResult,
        plain_attack_status,
        plain_failure_status,
        plain_summary,
    )

    idea = _idea("courier_backlog")
    low = AttackResult(
        idea,
        "valid",
        rows=[{"design": "switchback", "bias_pct": -30.4, "false_positive_rate": 0.05,
               "ci_coverage": 0.95, "power": 0.4, "note": ""}],
    )
    assert (
        plain_attack_status(low, "switchback", "Alternate cities over time")
        == "Broke the design: underestimates the lift by about 30% (bias)"
    )
    high = AttackResult(
        idea,
        "valid",
        rows=[{"design": "switchback", "bias_pct": 22.0, "false_positive_rate": 0.05,
               "ci_coverage": 0.95, "power": 0.4, "note": ""}],
    )
    assert plain_attack_status(high, "switchback") == (
        "Broke the design: overestimates the lift by about 22% (bias)"
    )
    held = AttackResult(
        idea,
        "valid",
        rows=[{"design": "switchback", "bias_pct": 1.0, "false_positive_rate": 0.05,
               "ci_coverage": 0.95, "power": 0.4, "note": ""}],
    )
    assert plain_attack_status(held, "switchback") == "Design held up"
    nan_attack = AttackResult(
        idea,
        "valid",
        rows=[{"design": "switchback", "bias_pct": float("nan"),
               "false_positive_rate": float("nan"), "ci_coverage": float("nan"),
               "power": float("nan"), "note": "MemoryError: out of memory"}],
    )
    assert plain_attack_status(nan_attack, "switchback") == (
        "Couldn't be scored — Couldn't run: the demo server ran out of memory"
    )
    leaky = AttackResult(
        idea,
        "valid",
        rows=[{"design": "switchback", "bias_pct": 0.0, "false_positive_rate": 0.14,
               "ci_coverage": 0.95, "power": 0.4, "note": ""}],
    )
    status = plain_attack_status(leaky, "switchback")
    assert status == (
        "Broke the design: shows wins that aren't real: calls a win ~14% of the "
        "time when there's no effect (false positives)"
    )
    assert plain_failure_status("moves_results: no change") == "Attack didn't change anything"
    rejected = AttackResult(idea, "rejected", error="no ```python code block found")
    assert plain_attack_status(rejected, "switchback") == (
        "Couldn't write a working attack — the model's reply didn't include a "
        "complete module"
    )

    report = type("R", (), {})()
    report.recommended_design = "switchback"
    report.attacks = [low, held, rejected]
    assert plain_summary(report) == (
        "1 blind spot found: things to monitor during your test "
        "(1 of 3 attacks broke the recommended design, switchback)."
    )
    clean = type("R", (), {})()
    clean.recommended_design = "switchback"
    clean.attacks = [held, rejected]
    assert plain_summary(clean) == (
        "No blind spots found: none of the 2 attacks broke the recommended "
        "design (switchback)."
    )
    # Scoring itself is covered in tests/test_redteam_score.py.


# --------------------------------------- how_to_detect / procedure_fix (#16, #21)
class _TwoProposeNexus:
    """Fake client serving queued propose replies and counting calls."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    def complete(self, messages, *, log=None, step="agent", **kwargs):
        self.calls += 1
        return _FakeResponse(self.replies.pop(0))


def test_parse_attacks_keeps_how_to_detect_and_procedure_fix():
    raw = _idea("courier_backlog")
    raw["how_to_detect"] = "  Check whether treated orders fall as the backlog grows. "
    raw["procedure_fix"] = " Balance the switch schedule across days. "
    ideas, rejected = parse_attacks({"attacks": [raw]})
    assert ideas[0].how_to_detect == (
        "Check whether treated orders fall as the backlog grows."
    )
    assert ideas[0].procedure_fix == "Balance the switch schedule across days."
    assert rejected == []


def test_propose_retries_once_when_how_to_detect_is_missing():
    missing = _idea("courier_backlog")
    missing.pop("how_to_detect")
    filled = _idea("courier_backlog")
    fake = _TwoProposeNexus([_proposal(missing), _proposal(filled)])
    ideas, rejected = propose_attacks(
        SPEC, "switchback", ["switchback"], ["spillover"], nexus=fake
    )
    assert fake.calls == 2  # one retry asking for the missing field
    assert ideas[0].how_to_detect == filled["how_to_detect"]
    assert rejected == []


def test_missing_how_to_detect_never_loses_the_attack_and_falls_back():
    """A missing how_to_detect is retried once, then the attack is kept and
    the watch note is built from its mechanism."""
    bare = _idea("courier_backlog")
    bare.pop("how_to_detect")
    fake = _TwoProposeNexus([_proposal(bare), _proposal(bare)])
    ideas, rejected = propose_attacks(
        SPEC, "switchback", ["switchback"], ["spillover"], nexus=fake
    )
    assert fake.calls == 2
    assert [idea.slug for idea in ideas] == ["courier_backlog"]
    assert ideas[0].how_to_detect == ""
    assert rejected == []
    note = no_fix_note(AttackResult(ideas[0], "valid", rows=[]))
    assert note == (
        "No design avoids this. Watch for it: Couriers get slower as backlog grows."
    )


def test_no_fix_note_uses_how_to_detect_and_procedure_fix():
    idea = AttackIdea(
        slug="courier_backlog",
        title="Courier backlog",
        mechanism="Couriers get slower as backlog grows.",
        intensity_key="backlog_days",
        default_intensity=0.3,
        brief="Reduce the treated rate when the backlog is long.",
        how_to_detect="Check whether treated orders fall as the backlog grows.",
        procedure_fix="Balance the switch schedule across days.",
    )
    attack = AttackResult(idea, "valid", rows=[])
    assert watch_text(attack) == "Check whether treated orders fall as the backlog grows."
    assert no_fix_note(attack) == (
        "No design avoids this. Watch for it: Check whether treated orders "
        "fall as the backlog grows. Procedure fix: Balance the switch "
        "schedule across days."
    )


def test_propose_prompt_asks_for_how_to_detect_and_procedure_fix():
    system = build_propose_messages(
        SPEC, "switchback", ["switchback"], ["spillover"]
    )[0]["content"]
    assert '"how_to_detect"' in system
    assert '"procedure_fix"' in system
    assert "a process step, not a different design" in system


# ------------------------------------------------ duplicate attack proposals
@pytest.mark.parametrize(
    "variant",
    [
        "Treated blocks land on weekends",
        "  treated blocks land on weekends!! ",
        "TREATED   blocks, land on weekends.",
        "Treated-blocks land on weekends?",
    ],
)
def test_parse_attacks_dedupes_normalized_titles_and_keeps_the_first(variant):
    first = {
        **_idea("first_attack", "Mechanism one.", key="one"),
        "title": "Treated blocks land on weekends",
    }
    second = {**_idea("second_attack", "Mechanism two.", key="two"), "title": variant}
    ideas, rejected = parse_attacks({"attacks": [first, second]})
    assert [idea.slug for idea in ideas] == ["first_attack"]
    assert any("duplicate attack" in item["reason"] for item in rejected)


def test_parse_attacks_dedupes_same_mechanism_for_same_target_design():
    base = _idea("first_attack", "Couriers slow down, treated rate falls.", key="one")
    dup = {
        **_idea("second_attack", "Couriers slow down treated rate falls!!", key="two"),
        "target_design": "switchback",
    }
    first = {**base, "target_design": "switchback"}
    ideas, rejected = parse_attacks({"attacks": [first, dup]})
    assert [idea.slug for idea in ideas] == ["first_attack"]
    assert any("duplicate attack" in item["reason"] for item in rejected)

    # Same mechanism aimed at a different design is not a duplicate.
    other_target = {**dup, "target_design": "geo"}
    ideas, rejected = parse_attacks({"attacks": [first, other_target]})
    assert [idea.slug for idea in ideas] == ["first_attack", "second_attack"]
    assert not any("duplicate attack" in item["reason"] for item in rejected)


def test_red_team_never_writes_or_scores_a_duplicate_proposal():
    first = {
        **_idea("first_attack", "Mechanism one.", key="one"),
        "title": "Treated blocks land on weekends",
    }
    second = {
        **_idea("second_attack", "Mechanism two.", key="two"),
        "title": "treated blocks land on weekends",
    }
    nexus = _ScriptedNexus(_proposal(first, second), [_fenced(VALID_ATTACK)])
    report = run_red_team(
        SPEC, "user_level", ["user_level"], None, nexus=nexus, n_runs=5
    )
    assert report.status == "ok"
    assert [attack.idea.slug for attack in report.attacks] == ["first_attack"]
    write_calls = [
        call for call in nexus.calls if call["step"].startswith("Red team: write ")
    ]
    assert len(write_calls) == 1
    assert any("duplicate attack" in item["reason"] for item in report.rejected_ideas)


def test_report_metrics_ranked_and_display_never_repeat_a_duplicate_row():
    idea_a = AttackIdea(
        slug="first_attack", title="Treated blocks land on weekends",
        mechanism="Mechanism one.", intensity_key="one", default_intensity=0.3,
        brief="b",
    )
    idea_b = AttackIdea(
        slug="second_attack", title="Treated blocks land on weekends!",
        mechanism="Mechanism two.", intensity_key="two", default_intensity=0.3,
        brief="b",
    )
    row = {
        "design": "switchback", "n_runs": 100, "true_effect": 0.03,
        "mean_estimate": 0.03, "bias_pct": 0.0, "false_positive_rate": 0.05,
        "power": 0.8, "ci_coverage": 0.95, "sd_estimate": 0.02,
        "runtime_s": 1.0, "note": "",
    }
    report = RedTeamReport(
        status="ok", recommended_design="switchback", designs=["switchback"],
        attacks=[
            AttackResult(idea_a, "valid", rows=[dict(row)]),
            AttackResult(idea_b, "valid", rows=[dict(row)]),
        ],
        baseline_rows=[{**row, "failure": "none"}],
        n_runs=100,
    )
    assert len(report.unique_attacks()) == 1
    assert len(report.metrics()) == 1
    assert len(report.ranked()) == 1
