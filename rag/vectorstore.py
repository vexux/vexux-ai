"""Normalized cosine-similarity search backed by a FAISS flat inner-product index."""

from __future__ import annotations

import faiss
import numpy as np


class VectorStore:
    def __init__(self, dimension: int) -> None:
        if not isinstance(dimension, int) or isinstance(dimension, bool) or dimension <= 0:
            raise ValueError("Vector dimension must be a positive integer.")
        self.dimension = dimension
        self.index = faiss.IndexFlatIP(dimension)
        self.documents: list[dict] = []

    @property
    def vector_count(self) -> int:
        return int(self.index.ntotal)

    def add(self, vectors, documents) -> None:
        values = np.asarray(vectors, dtype=np.float32)
        if values.ndim != 2:
            raise ValueError("Embedding vectors must be a two-dimensional array.")
        if values.shape[1] != self.dimension:
            raise ValueError(
                f"Embedding dimension {values.shape[1]} does not match index "
                f"dimension {self.dimension}."
            )
        if values.shape[0] != len(documents):
            raise ValueError(
                "Each embedding vector must have a corresponding document."
            )
        if not np.isfinite(values).all():
            raise ValueError("Embedding vectors must contain only finite values.")
        if not documents:
            return

        values = np.ascontiguousarray(values)
        norms = np.linalg.norm(values, axis=1, keepdims=True)
        if np.any(norms == 0):
            raise ValueError("Embedding vectors must not have zero length.")
        values /= norms
        self.index.add(values)
        self.documents.extend(documents)

    def search(self, query_vector, k: int = 3) -> list[dict]:
        if not isinstance(k, int) or isinstance(k, bool) or k <= 0:
            raise ValueError("Search top_k must be a positive integer.")
        if self.vector_count == 0:
            return []

        query = np.asarray(query_vector, dtype=np.float32)
        if query.ndim == 1:
            query = query.reshape(1, -1)
        if query.ndim != 2 or query.shape[0] != 1:
            raise ValueError("Search query must contain exactly one vector.")
        if query.shape[1] != self.dimension:
            raise ValueError(
                f"Search query dimension {query.shape[1]} does not match index "
                f"dimension {self.dimension}."
            )
        if not np.isfinite(query).all():
            raise ValueError("Search query vector must contain only finite values.")
        norm = np.linalg.norm(query, axis=1, keepdims=True)
        if np.any(norm == 0):
            raise ValueError("Search query vector must not have zero length.")
        query = np.ascontiguousarray(query / norm, dtype=np.float32)

        scores, indices = self.index.search(query, min(k, self.vector_count))
        results = []
        for score, index in zip(scores[0], indices[0]):
            if index < 0:
                continue
            stored_document = self.documents[index]
            results.append(
                {
                    "score": float(np.clip(score, -1.0, 1.0)),
                    "document": stored_document["content"],
                    **{
                        key: value
                        for key, value in stored_document.items()
                        if key != "content"
                    },
                }
            )
        return results
