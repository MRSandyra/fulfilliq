from pathlib import Path

import pytest

from fulfilliq.ml.score import score_aggregate


def test_scoring_refuses_before_any_model_or_checksum_access(tmp_path, monkeypatch):
    def forbidden_read(*args, **kwargs):
        raise AssertionError("A disabled scorer must not inspect an untrusted model")

    monkeypatch.setattr(Path, "read_bytes", forbidden_read)
    with pytest.raises(PermissionError, match="ML_SCORING_DISABLED"):
        score_aggregate(tmp_path, tmp_path, tmp_path / "public")
    assert not (tmp_path / "public").exists()
