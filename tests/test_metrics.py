import pytest

from eval.metrics import Graded, answer_metrics, hit_at_k, numeric_correct, recall_at_k


def test_recall_at_k():
    runs = [(["a", "b", "c"], ["c"]), (["x", "y", "z"], ["q"]), (["m", "n"], ["m", "zz"])]
    assert recall_at_k(runs, [1, 3]) == {1: pytest.approx(1 / 3), 3: pytest.approx(2 / 3)}
    assert recall_at_k(runs, [3], mode="all") == {3: pytest.approx(1 / 3)}
    assert hit_at_k(["a", "b"], ["a", "b"], 2, "all") and not hit_at_k(["a", "b"], ["a", "b"], 1, "all")
    with pytest.raises(ValueError):
        hit_at_k(["a"], [], 1)


@pytest.mark.parametrize("pred,gold,ok", [
    ("7.76", "7.8", True),       # rounds to gold's precision
    ("7.74", "7.8", True),       # within 1%
    ("7.6", "7.8", False),
    ("1000", "1009", True),      # 0.9% off
    ("1000", "1011", False),
    ("-5", "5", False),          # sign matters
    ("0", "0", True),
    ("0.6", "0", False),
    ("0.4", "0", True),          # rounds to 0 at gold's precision
])
def test_numeric_correct(pred, gold, ok):
    assert numeric_correct(pred, gold) is ok


def test_answer_metrics():
    rows = [
        Graded(True, "answered", True), Graded(True, "answered", True), Graded(True, "answered", False),
        Graded(True, "abstained"), Graded(True, "failed"),
        Graded(False, "abstained"), Graded(False, "abstained"), Graded(False, "answered"),
    ]
    m = answer_metrics(rows)
    assert m["n"] == 8 and m["n_answerable"] == 5 and m["n_unanswerable"] == 3
    assert m["accuracy"] == pytest.approx(2 / 5)
    assert m["wrong_answer_rate"] == pytest.approx(2 / 8)      # one wrong + one answered-unanswerable
    assert m["abstain_precision"] == pytest.approx(2 / 3)
    assert m["abstain_recall"] == pytest.approx(2 / 3)
    assert m["failed_rate"] == pytest.approx(1 / 8)


def test_answer_metrics_edge_cases():
    assert answer_metrics([Graded(True, "answered", True)])["abstain_precision"] is None
    with pytest.raises(ValueError):
        answer_metrics([Graded(True, "answered")])             # ungraded answer
    with pytest.raises(ValueError):
        answer_metrics([])
