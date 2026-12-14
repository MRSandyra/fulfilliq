"""Operational ML is disabled. Research training does not establish model trust."""

from pathlib import Path


def score_aggregate(model_dir: Path, prepared_dir: Path, output: Path) -> dict:
    raise PermissionError("ML_SCORING_DISABLED: untrusted pickle/joblib loading is not supported")
