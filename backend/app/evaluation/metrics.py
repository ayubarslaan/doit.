"""Reproducible pass@k and pass^k reliability metrics."""


def reliability_metrics(runs: list[bool]) -> dict:
    if not runs:
        return {"k": 0, "pass_at_k": 1.0, "pass_power_k": 1.0}
    passed = sum(bool(item) for item in runs)
    return {"k": len(runs), "pass_at_k": 1.0 if passed else 0.0,
            "pass_power_k": 1.0 if passed == len(runs) else 0.0,
            "successful_runs": passed}


def repeat_evaluation(evaluate, k: int) -> dict:
    if not isinstance(k, int) or isinstance(k, bool) or not 1 <= k <= 100:
        raise ValueError("k must be an integer between 1 and 100")
    runs = [bool(evaluate()) for _ in range(k)]
    return {**reliability_metrics(runs), "runs": runs}


def summarize_repeated_reports(reports: list[dict]) -> dict:
    if not reports:
        return {"runs": 0, "pass_at_k": 1.0, "pass_power_k": 1.0, "scenario_metrics": {}}
    by_case: dict[str, list[bool]] = {}
    for report in reports:
        for item in report.get("results", []):
            by_case.setdefault(item["case_id"], []).append(bool(item["passed"]))
    metrics = {case_id: reliability_metrics(values) for case_id, values in sorted(by_case.items())}
    return {"runs": len(reports), "pass_at_k": 1.0 if any(r.get("pass_rate", 0) == 1 for r in reports) else 0.0,
            "pass_power_k": 1.0 if all(r.get("pass_rate", 0) == 1 for r in reports) else 0.0,
            "scenario_metrics": metrics}
