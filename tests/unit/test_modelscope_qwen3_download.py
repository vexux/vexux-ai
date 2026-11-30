import hashlib
from pathlib import Path
import sys
from types import ModuleType

import pytest

import scripts.download_qwen3_1_7b_gguf as downloader


def install_modelscope_mock(monkeypatch, callback):
    module = ModuleType("modelscope")
    module.snapshot_download = callback
    monkeypatch.setitem(sys.modules, "modelscope", module)


def test_download_uses_modelscope_file_filter_and_validates_artifact(
    monkeypatch, tmp_path
):
    content = b"small mocked GGUF"
    calls = []

    def snapshot_download(**kwargs):
        calls.append(kwargs)
        Path(kwargs["local_dir"], downloader.MODEL_FILE).write_bytes(content)
        return kwargs["local_dir"]

    install_modelscope_mock(monkeypatch, snapshot_download)
    monkeypatch.setattr(downloader, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(downloader, "EXPECTED_SIZE", len(content))
    monkeypatch.setattr(
        downloader,
        "EXPECTED_SHA256",
        hashlib.sha256(content).hexdigest(),
    )

    result = downloader.download_model()

    assert result == tmp_path / "Qwen3-1.7B-Q4_K_M.gguf"
    assert result.read_bytes() == content
    assert len(calls) == 1
    assert calls[0]["model_id"] == "QuantFactory/Qwen3-1.7B-GGUF"
    assert calls[0]["revision"] == downloader.MODEL_REVISION
    assert calls[0]["allow_file_pattern"] == "Qwen3-1.7B.Q4_K_M.gguf"
    assert Path(calls[0]["local_dir"]).parent == tmp_path


def test_download_refuses_to_replace_existing_model(monkeypatch, tmp_path):
    destination = tmp_path / "Qwen3-1.7B-Q4_K_M.gguf"
    destination.write_bytes(b"keep existing")
    monkeypatch.setattr(downloader, "OUTPUT_DIR", tmp_path)

    def unexpected_download(**_kwargs):
        pytest.fail("ModelScope should not be called for an existing target.")

    install_modelscope_mock(monkeypatch, unexpected_download)

    with pytest.raises(FileExistsError, match="Refusing to overwrite"):
        downloader.download_model()

    assert destination.read_bytes() == b"keep existing"


def test_download_rejects_unexpected_artifact_hash(monkeypatch, tmp_path):
    content = b"not the pinned artifact"

    def snapshot_download(**kwargs):
        Path(kwargs["local_dir"], downloader.MODEL_FILE).write_bytes(content)
        return kwargs["local_dir"]

    install_modelscope_mock(monkeypatch, snapshot_download)
    monkeypatch.setattr(downloader, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(downloader, "EXPECTED_SIZE", len(content))
    monkeypatch.setattr(downloader, "EXPECTED_SHA256", "0" * 64)

    with pytest.raises(RuntimeError, match="SHA-256 does not match"):
        downloader.download_model()

    assert not (tmp_path / "Qwen3-1.7B-Q4_K_M.gguf").exists()
    assert list(tmp_path.iterdir()) == []
