"""Download the pinned BGE Sentence-Transformers model from ModelScope."""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory


MODEL_ID = "BAAI/bge-small-en-v1.5"
MODEL_REVISION = "160f4d645d32abe3cabc5af6b6b39823eadf3c0e"
MODEL_WEIGHT = "model.safetensors"
EXPECTED_WEIGHT_SIZE = 133_466_304
EXPECTED_WEIGHT_SHA256 = (
    "3c9f31665447c8911517620762200d2245a2518d6e7208acc78cd9db317e21ad"
)
MODEL_FILES = (
    "config.json",
    "config_sentence_transformers.json",
    "configuration.json",
    "modules.json",
    "sentence_bert_config.json",
    "special_tokens_map.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "vocab.txt",
    "model.safetensors",
    "1_Pooling/config.json",
)
MODEL_DIR = (
    Path(__file__).resolve().parents[1]
    / "models"
    / "embeddings"
    / "bge-small-en-v1.5"
)
CHUNK_SIZE = 1024 * 1024


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as model_file:
        for chunk in iter(lambda: model_file.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_model() -> Path:
    """Fetch only the pinned BGE model files and verify its weight artifact."""
    MODEL_DIR.parent.mkdir(parents=True, exist_ok=True)
    if MODEL_DIR.exists():
        raise FileExistsError(
            f"Refusing to overwrite existing embedding model directory: {MODEL_DIR}"
        )

    try:
        from modelscope import snapshot_download
    except ImportError as exc:
        raise RuntimeError(
            "ModelScope is required. Install the declared project requirements "
            "into the existing Vexux .venv."
        ) from exc

    with TemporaryDirectory(
        dir=MODEL_DIR.parent,
        prefix=".bge-small-en-v1.5-",
    ) as temporary_directory:
        staging_path = Path(temporary_directory) / "model"
        staging_path.mkdir()
        snapshot_download(
            model_id=MODEL_ID,
            revision=MODEL_REVISION,
            allow_file_pattern=list(MODEL_FILES),
            local_dir=str(staging_path),
        )
        weight_path = staging_path / MODEL_WEIGHT
        if not weight_path.is_file():
            raise RuntimeError(
                f"ModelScope did not produce the required '{MODEL_WEIGHT}' file."
            )
        actual_size = weight_path.stat().st_size
        if actual_size != EXPECTED_WEIGHT_SIZE:
            raise RuntimeError(
                f"Downloaded embedding weight size was {actual_size} bytes; "
                f"expected {EXPECTED_WEIGHT_SIZE} bytes."
            )
        actual_hash = _sha256(weight_path)
        if actual_hash != EXPECTED_WEIGHT_SHA256:
            raise RuntimeError(
                "Downloaded embedding weight SHA-256 does not match the "
                f"ModelScope metadata: {actual_hash}"
            )

        missing = [
            filename
            for filename in MODEL_FILES
            if not (staging_path / filename).is_file()
        ]
        if missing:
            raise RuntimeError(
                "ModelScope snapshot is missing required Sentence-Transformers "
                f"files: {', '.join(missing)}"
            )
        os.rename(staging_path, MODEL_DIR)

    return MODEL_DIR


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Explicitly download and verify the pinned BGE embedding model "
            "from ModelScope."
        )
    )
    parser.parse_args(argv)
    downloaded_path = download_model()
    print(
        f"Verified ModelScope embedding model: {downloaded_path} "
        f"({EXPECTED_WEIGHT_SIZE} bytes; SHA-256 {EXPECTED_WEIGHT_SHA256})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
