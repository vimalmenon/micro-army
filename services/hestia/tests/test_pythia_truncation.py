import pytest
from pythia_client import _truncate_history


def turns(*pairs):
    return [{"question": q, "answer": a} for q, a in pairs]


def test_empty_history():
    assert _truncate_history([], 8, 8000, 2000) == []
    assert _truncate_history(None, 8, 8000, 2000) == []


def test_within_budget_unchanged():
    turns_list = turns(("q1", "a1"), ("q2", "a2"), ("q3", "a3"))

    assert _truncate_history(turns_list, 8, 8000, 2000) == turns_list


def test_max_turns_drops_oldest():
    turns_list = turns(*[(f"q{i}", f"a{i}") for i in range(10)])

    result = _truncate_history(turns_list, 3, 0, 0)

    assert len(result) == 3
    assert result == turns_list[-3:]


def test_max_chars_drops_oldest():
    turns_list = turns(
        ("q1", "a" * 100),
        ("q2", "b" * 100),
        ("q3", "c" * 100),
    )

    result = _truncate_history(turns_list, 0, 250, 0)

    assert result == turns_list[-len(result) :]
    assert all(turn in turns_list for turn in result)
    assert sum(len(f"Q: {t['question']}\nA: {t['answer']}") for t in result) <= 250
    assert len(result) < len(turns_list)


def test_per_turn_clamp():
    question = "question"
    result = _truncate_history(
        turns((question, "a" * 5000)),
        0,
        0,
        100,
    )

    assert len(result) == 1
    assert len(f"Q: {question}\nA: {result[0]['answer']}") <= 100
    assert result[0]["question"] == question


def test_always_keeps_newest_even_if_over_budget():
    newest = {"question": "new", "answer": "x" * 500}
    history = turns(("old1", "a"), ("old2", "b")) + [newest]

    result = _truncate_history(history, 0, 50, 0)

    assert len(result) >= 1
    assert result[-1] == newest


def test_chronological_order_preserved():
    original = turns(*[(f"q{i}", f"a{i}") for i in range(5)])

    result = _truncate_history(original, 3, 0, 0)

    assert [t["question"] for t in result] == [
        original[2]["question"],
        original[3]["question"],
        original[4]["question"],
    ]


def test_zero_budgets_disable_limits():
    history = turns(*[(f"q{i}", f"a{i}") for i in range(6)])

    assert _truncate_history(history, 0, 0, 0) == history


def test_negative_budgets_disable_limits():
    history = turns(*[(f"q{i}", f"a{i}") for i in range(6)])

    assert _truncate_history(history, -1, -1, -1) == history


def test_skips_non_dict_turns():
    history = [
        {"question": "q1", "answer": "a1"},
        "garbage",
        {"question": "q2", "answer": "a2"},
    ]

    assert _truncate_history(history, 8, 8000, 2000) == [
        {"question": "q1", "answer": "a1"},
        {"question": "q2", "answer": "a2"},
    ]


def test_no_summarization():
    result = _truncate_history(
        turns(("original question", "original answer")),
        8,
        8000,
        2000,
    )

    assert set(result[0].keys()) == {"question", "answer"}
    assert result[0]["question"] == "original question"
    assert result[0]["answer"] == "original answer"


def test_oversized_question_clamp_branch():
    # Question itself is so long that even "Q: {q}\nA: " exceeds the per-turn
    # clamp -> exercises the question-truncation branch (lines 53-54).
    huge_q = "x" * 500
    history = [{"question": huge_q, "answer": "a"}]
    result = _truncate_history(history, 0, 0, 50)
    assert len(result) == 1
    q = result[0]["question"]
    assert len(f"Q: {q}\nA: {result[0]['answer']}") <= 50
    assert len(q) <= 50
