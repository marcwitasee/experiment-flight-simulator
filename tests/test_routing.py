"""Tests for the routing-log wrapper."""

import pytest

from experiment_flight_sim import ROUTING_COLUMNS, RoutingLog


def test_context_manager_records_step_and_timing():
    log = RoutingLog()
    with log.step("parse", model="fast") as record:
        record.add_usage({"prompt_tokens": 120, "completion_tokens": 30})

    assert len(log) == 1
    (entry,) = log.records
    assert entry.step == "parse"
    assert entry.model == "fast"
    assert entry.status == "ok"
    assert entry.seconds >= 0
    assert entry.prompt_tokens == 120
    assert entry.completion_tokens == 30
    assert entry.total_tokens == 150


def test_usage_from_object_with_input_output_names():
    class Usage:
        input_tokens = 40
        output_tokens = 10

    class Response:
        usage = Usage()

    log = RoutingLog()
    with log.step("plan", model="strong") as record:
        record.add_usage(Response())

    entry = log.records[0]
    assert (entry.prompt_tokens, entry.completion_tokens, entry.total_tokens) == (40, 10, 50)


def test_missing_usage_is_none():
    log = RoutingLog()
    with log.step("recommend", model="strong") as record:
        record.add_usage(None)

    entry = log.records[0]
    assert entry.total_tokens is None


def test_failed_step_is_logged_and_reraised():
    log = RoutingLog()
    with pytest.raises(RuntimeError, match="boom"):
        with log.step("simulate", model="fast"):
            raise RuntimeError("boom")

    assert len(log) == 1
    assert log.records[0].status == "error"
    assert "RuntimeError: boom" in log.records[0].error


def test_manual_record_and_totals():
    log = RoutingLog()
    log.record("simulate", "local Python", seconds=1.234)
    log.record("parse", "fast", seconds=0.5, usage={"prompt_tokens": 10, "total_tokens": 12})

    totals = log.totals()
    assert totals["steps"] == 2
    assert totals["seconds"] == 1.734
    assert totals["total_tokens"] == 12


def test_to_dataframe_shape():
    log = RoutingLog()
    log.record("parse", "fast", seconds=0.1)
    frame = log.to_dataframe()

    assert list(frame.columns) == list(ROUTING_COLUMNS)
    assert len(frame) == 1
    assert frame.loc[0, "step"] == "parse"
