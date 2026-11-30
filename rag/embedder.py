"""Lazy CPU embeddings from a pre-downloaded local Sentence-Transformers model."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Sequence

import numpy as np


DEFAULT_MODEL_ID = "BAAI/bge-small-en-v1.5"
DEFAULT_MODEL_PATH = (
    Path(__file__).resolve().parents[1]
    / "models"
    / "embeddings"
    / "bge-small-en-v1.5"
)


class Embedder:
    def __init__(
        self,
        model_name: str = DEFAULT_MODEL_ID,
        model_path: str | Path = DEFAULT_MODEL_PATH,
    ) -> None:
        self.model_name = model_name
        self.model_path = Path(model_path).expanduser()
        self.model: Any = None
        self._load_lock = threading.Lock()

    @staticmethod
    def model_files_present(model_path: str | Path) -> bool:
        path = Path(model_path).expanduser()
        has_config = (path / "config.json").is_file()
        has_sentence_transformer_config = (path / "modules.json").is_file()
        has_pooling_config = (path / "1_Pooling" / "config.json").is_file()
        has_weights = any(
            (path / filename).is_file()
            for filename in ("model.safetensors", "pytorch_model.bin")
        )
        has_tokenizer = any(
            (path / filename).is_file()
            for filename in ("tokenizer.json", "vocab.txt")
        )
        return (
            path.is_dir()
            and has_config
            and has_sentence_transformer_config
            and has_pooling_config
            and has_weights
            and has_tokenizer
        )

    def _ensure_model(self) -> Any:
        if self.model is not None:
            return self.model
        with self._load_lock:
            if self.model is not None:
                return self.model
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:
                raise RuntimeError(
                    "RAG requires the 'sentence-transformers' package. Install "
                    "the declared requirements into the existing Vexux .venv."
                ) from exc

            if not self.model_files_present(self.model_path):
                raise FileNotFoundError(
                    f"Local embedding model files are missing or incomplete at "
                    f"'{self.model_path}'. Run "
                    "'python -m scripts.download_bge_embedding_model' from the "
                    "repository root. Model loading is offline-only."
                )
            try:
                model = SentenceTransformer(
                    str(self.model_path),
                    device="cpu",
                    local_files_only=True,
                )
            except Exception as exc:
                raise RuntimeError(
                    f"Could not initialize local embedding model "
                    f"'{self.model_name}' from '{self.model_path}'. Confirm "
                    "the local files and compatible dependencies."
                ) from exc
            self.model = model
            return model

    def encode(self, texts: str | Sequence[str]) -> np.ndarray:
        if isinstance(texts, str):
            values = [texts]
        else:
            values = list(texts)
        if not values:
            raise ValueError("Embedding input must contain at least one text.")
        if any(not isinstance(text, str) or not text.strip() for text in values):
            raise ValueError("Every embedding input must be a non-empty string.")

        model = self._ensure_model()
        try:
            vectors = np.asarray(
                model.encode(
                    values,
                    convert_to_numpy=True,
                    normalize_embeddings=False,
                    show_progress_bar=False,
                ),
                dtype=np.float32,
            )
        except Exception as exc:
            raise RuntimeError("The embedding model failed to encode text.") from exc

        if vectors.ndim != 2 or vectors.shape[0] != len(values):
            raise ValueError(
                "Embedding model must return one two-dimensional vector per input text."
            )
        if vectors.shape[1] == 0 or not np.isfinite(vectors).all():
            raise ValueError("Embedding vectors must have a finite non-zero dimension.")

        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        if np.any(norms == 0):
            raise ValueError("Embedding model returned a zero-length vector.")
        return np.ascontiguousarray(vectors / norms, dtype=np.float32)
