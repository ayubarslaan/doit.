from pathlib import Path

from app.evaluation.judges import run_dataset


def test_core_behavior_eval_dataset_passes():
    dataset = Path(__file__).parents[1] / "evals" / "core_behaviors.jsonl"
    result = run_dataset(dataset)
    assert result["total"] == 20
    assert result["passed"] == 20
    assert result["pass_rate"] == 1.0
    assert result["dataset_sha256"]
    assert "trajectory" in result["dimensions"]
    assert "language_priority" in result["dimensions"]


def test_reliability_metrics_are_pass_at_k_and_pass_power_k():
    from app.evaluation.metrics import reliability_metrics, summarize_repeated_reports
    assert reliability_metrics([False, True, False])["pass_at_k"] == 1.0
    assert reliability_metrics([False, True, False])["pass_power_k"] == 0.0
    assert summarize_repeated_reports([{"pass_rate": 1.0, "results": [{"case_id": "x", "passed": True}]},
                                       {"pass_rate": 1.0, "results": [{"case_id": "x", "passed": True}]}])["scenario_metrics"]["x"]["pass_power_k"] == 1.0
