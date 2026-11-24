import pytest

from eval.apply_grades import grade


def _q(qid, qtype, answerable, status, auto):
    return {"question_id": qid, "type": qtype, "answerable": answerable, "status": status, "auto_correct": auto}


ANSWERS = {"config": "c", "git_sha": "abc", "testset_sha256": "0" * 64, "per_question": [
    _q("f1", "fact", True, "answered", None),
    _q("f2", "fact", True, "abstained", False),
    _q("t1", "table", True, "answered", True),
    _q("t2", "table", True, "answered", True),
    _q("u1", "unanswerable", False, "abstained", True),
    _q("u2", "unanswerable", False, "answered", False),
]}


def test_human_grades_override_and_metrics_follow_the_plan_definitions():
    out = grade(ANSWERS, {
        "f1": {"correct": True, "citation_supported": True},
        "f2": {"root_cause": "wrongly_abstained"},
        "t2": {"correct": False, "root_cause": "unit_scale", "citation_supported": False},
        "u2": {"root_cause": "should_have_abstained"},
    })
    m = out["metrics"]
    assert m["accuracy"] == 2 / 4                       # f1, t1 correct of 4 answerable
    assert m["wrong_answer_rate"] == 2 / 6              # t2 wrong, u2 answered an unanswerable question
    assert m["abstain_recall"] == 1 / 2 and m["abstain_precision"] == 1 / 2
    assert out["by_type"]["table"] == {"n": 2, "answered": 2, "abstained": 0, "failed": 0, "correct": 1}
    assert out["root_causes"] == {"wrongly_abstained": 1, "unit_scale": 1, "should_have_abstained": 1}
    assert out["citation_support"] == {"graded": 2, "supported": 1}
    assert out["auto_vs_human"] == {"compared": 1, "agree": 0}      # t2: auto said right, the person said wrong


def test_an_ungraded_answer_stops_the_computation():
    with pytest.raises(ValueError, match="f1"):
        grade(ANSWERS, {})
    with pytest.raises(ValueError, match="root cause"):
        grade(ANSWERS, {"f1": {"correct": True, "root_cause": "bad luck"}})
