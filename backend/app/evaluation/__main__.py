"""Run deterministic agent release-gate evaluations."""
import json
import sys
from pathlib import Path

from app.evaluation.judges import run_dataset

dataset = Path(__file__).parents[2] / "evals" / "core_behaviors.jsonl"
report = run_dataset(dataset)
print(json.dumps(report, indent=2))
sys.exit(0 if report["pass_rate"] == 1.0 else 1)
