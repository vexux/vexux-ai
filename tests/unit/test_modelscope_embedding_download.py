import hashlib
from pathlib import Path
import sys
from types import ModuleType

import pytest

import scripts.download_bge_embedding_model as downloader


def _install_modelscope(monkeypatch, download):
    module = ModuleType("modelscope")
    module.snapshot_download = download
    monkeypatch.setitem(sys.modules, "modelscope", module)


def _write_files(root: Path, weight: bytes) -> None:
    for relative_path in downloader.MODEL_FILES:
        target = root / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(weight if relative_path == downloader.MODEL_WEIGHT else b"config")


def test_downloader_filters_to_pinned_modelscope_files_and_verifies_weight(
    monkeypatch, tmp_path
):
    weight = b"fixture weights"
    calls = []

    def snapshot_download(**kwargs):
        calls.append(kwargs)
        _write_files(Path(kwargs["local_dir"]), weight)
        return kwargs["local_dir"]

    _install_modelscope(monkeypatch, snapshot_download)
    target = tmp_path / "bge-small-en-v1.5"
    monkeypatch.setattr(downloader, "MODEL_DIR", target)
    monkeypatch.setattr(downloader, "EXPECTED_WEIGHT_SIZE", len(weight))
    monkeypatch.setattr(
        downloader,
        "EXPECTED_WEIGHT_SHA256",
        hashlib.sha256(weight).hexdigest(),
    )

    result = downloader.download_model()

    assert result == target
    assert (target / downloader.MODEL_WEIGHT).read_bytes() == weight
    assert len(calls) == 1
    assert calls[0]["model_id"] == "BAAI/bge-small-en-v1.5"
    assert calls[0]["revision"] == downloader.MODEL_REVISION
    assert set(calls[0]["allow_file_pattern"]) == set(downloader.MODEL_FILES)
    assert "pytorch_model.bin" not in calls[0]["allow_file_pattern"]


def test_downloader_refuses_to_replace_existing_model(monkeypatch, tmp_path):
    target = tmp_path / "existing-model"
    target.mkdir()
    sentinel = target / "keep.txt"
    sentinel.write_text("unchanged", encoding="utf-8")
    monkeypatch.setattr(downloader, "MODEL_DIR", target)

    def unexpected_download(**_kwargs):
        pytest.fail("Existing models must never be overwritten.")

    _install_modelscope(monkeypatch, unexpected_download)

    with pytest.raises(FileExistsError, match="Refusing to overwrite"):
        downloader.download_model()

    assert sentinel.read_text(encoding="utf-8") == "unchanged"


def test_downloader_discards_incomplete_or_invalid_model(monkeypatch, tmp_path):
    weight = b"invalid weight artifact"

    def snapshot_download(**kwargs):
        _write_files(Path(kwargs["local_dir"]), weight)
        return kwargs["local_dir"]

    _install_modelscope(monkeypatch, snapshot_download)
    target = tmp_path / "bge"
    monkeypatch.setattr(downloader, "MODEL_DIR", target)
    monkeypatch.setattr(downloader, "EXPECTED_WEIGHT_SIZE", len(weight))
    monkeypatch.setattr(downloader, "EXPECTED_WEIGHT_SHA256", "0" * 64)

    with pytest.raises(RuntimeError, match="SHA-256 does not match"):
        downloader.download_model()

    assert not target.exists()
    assert list(tmp_path.iterdir()) == []


def test_downloader_help_does_not_start_a_download(monkeypatch, capsys):
    def unexpected_download():
        pytest.fail("Displaying CLI help must not start a model download.")

    monkeypatch.setattr(downloader, "download_model", unexpected_download)

    with pytest.raises(SystemExit) as exc_info:
        downloader.main(["--help"])

    assert exc_info.value.code == 0
    assert "Explicitly download" in capsys.readouterr().out
