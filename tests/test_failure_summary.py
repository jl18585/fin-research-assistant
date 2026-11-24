import json

from eval.failure_summary import collect, summarise


def test_cases_instances_screened_and_current(tmp_path):
    (tmp_path / "v1_a.json").write_text(json.dumps({
        "_meta": {"run": "x"},
        "q1": {"correct": False, "root_cause": "retrieval_miss", "note": "not in context"},
        "q2": {"correct": True},
        "q3": {"correct": False, "root_cause": "other", "note": "reference disputed. Screened (rule 2)"},
    }))
    (tmp_path / "v3-holdout_b.json").write_text(json.dumps({
        "q1": {"correct": False, "root_cause": "retrieval_miss", "note": "again"},
        "q4": {"correct": False, "root_cause": "validator_false_block", "note": "blocked"},
        "q5": {"correct": True, "root_cause": "calculation", "note": "right conclusion, other definition"},
    }))
    s = summarise(collect(tmp_path), ["v3-holdout"])
    assert s["by_cause"]["retrieval_miss"] == {"cases": 1, "instances": 2, "cases_current": 1, "instances_current": 1}
    assert s["by_cause"]["validator_false_block"]["cases"] == 1
    assert s["by_cause"]["calculation"]["cases"] == 1
    assert s["by_cause"]["other"]["cases"] == 0
    assert s["screened"] == {"questions": ["q3"], "instances": 1}
    assert s["total"] == {"cases": 3, "instances": 4, "cases_current": 3}
