"""Download the pinned Qwen3-1.7B Q4_K_M artifact from ModelScope."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory


MODEL_ID = "QuantFactory/Qwen3-1.7B-GGUF"
MODEL_REVISION = "a9b8d97b86988145b4c3f52514dbb27b0bc1621b"
MODEL_FILE = "Qwen3-1.7B.Q4_K_M.gguf"
EXPECTED_SIZE = 1_282_439_264
EXPECTED_SHA256 = (
    "a7ea6195f912a6ae496b3c7b16c6f7594d72140eeea8eb16ac5fa7bec8964dfd"
)
OUTPUT_DIR = Path(__file__).resolve().parents[1] / "models" / "gguf"
CHUNK_SIZE = 1024 * 1024


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as model_file:
        for chunk in iter(lambda: model_file.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_model() -> Path:
    """Fetch only the pinned Q4_K_M file without replacing an existing model."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    destination = OUTPUT_DIR / "Qwen3-1.7B-Q4_K_M.gguf"
    if destination.exists():
        raise FileExistsError(
            f"Refusing to overwrite existing model file: {destination}"
        )

    try:
        from modelscope import snapshot_download
    except ImportError as exc:
        raise RuntimeError(
            "ModelScope is required. Run this command with the existing Vexux "
            "environment's Python interpreter."
        ) from exc

    with TemporaryDirectory(
        dir=OUTPUT_DIR,
        prefix=".qwen3-1.7b-q4-k-m-",
    ) as staging_dir:
        staging_path = Path(staging_dir)
        snapshot_download(
            model_id=MODEL_ID,
            revision=MODEL_REVISION,
            allow_file_pattern=MODEL_FILE,
            local_dir=str(staging_path),
        )
        downloaded_file = staging_path / MODEL_FILE
        if not downloaded_file.is_file():
            raise RuntimeError(
                "ModelScope completed without producing the requested file "
                f"'{MODEL_FILE}' in the staging directory."
            )
        actual_size = downloaded_file.stat().st_size
        if actual_size != EXPECTED_SIZE:
            raise RuntimeError(
                f"Downloaded GGUF size was {actual_size} bytes; expected "
                f"{EXPECTED_SIZE} bytes for the pinned ModelScope revision."
            )
        actual_sha256 = _sha256(downloaded_file)
        if actual_sha256 != EXPECTED_SHA256:
            raise RuntimeError(
                "Downloaded GGUF SHA-256 does not match the ModelScope "
                f"metadata for the pinned revision: {actual_sha256}"
            )

        try:
            os.link(downloaded_file, destination)
        except FileExistsError as exc:
            raise FileExistsError(
                f"Refusing to overwrite existing model file: {destination}"
            ) from exc

    return destination


if __name__ == "__main__":
    downloaded_path = download_model()
    print(
        f"Verified ModelScope GGUF: {downloaded_path} "
        f"({EXPECTED_SIZE} bytes, SHA-256 {EXPECTED_SHA256})"
    )
