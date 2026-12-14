"""Holds the fault-injection results (eval/mutation.py) where they are, so a change can't quietly lower them."""

import pytest

from eval.mutation import evaluate


@pytest.fixture(scope="module")
def summary():
    return evaluate()


def test_corpus_is_the_committed_one(summary):
    assert summary["corpus"]["documents"] == 5
    assert summary["corpus"]["facts"] == 321


@pytest.mark.parametrize("group", ["claims", "translation"])
def test_native_checks_catch_every_injected_error_and_reject_no_correct_item(summary, group):
    block = summary["headline"][group]
    assert block["errors_caught"]["rate"] == 1.0
    assert block["correct_wrongly_rejected"]["hits"] == 0


def test_ocr_checks_stay_within_their_measured_rates(summary):
    block = summary["headline"]["ocr"]
    assert block["errors_caught"]["rate"] >= 0.99
    assert block["correct_wrongly_rejected"]["rate"] <= 0.05
