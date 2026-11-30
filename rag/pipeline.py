"""Lazy policy-document indexing, retrieval, filtering, and grounded answers."""

from __future__ import annotations

import math
from pathlib import Path
import threading

from rag.chunker import TextChunker
from rag.embedder import DEFAULT_MODEL_ID, DEFAULT_MODEL_PATH, Embedder
from rag.loader import DocumentLoader
from rag.prompt_builder import PromptBuilder
from rag.retriever import Retriever
from rag.vectorstore import VectorStore


NO_RELEVANT_CONTEXT = (
    "No sufficiently relevant knowledge context was found to answer that question."
)


class RAGRetrievalError(RuntimeError):
    """Raised when policy documents cannot be embedded or searched."""


class RAGGenerationError(RuntimeError):
    """Raised when the configured model provider cannot answer retrieved context."""


class RAGPipeline:
    def __init__(
        self,
        top_k: int = 3,
        relevance_threshold: float | None = 0.5,
        enable_inference: bool = True,
        documents_path: str | Path | None = None,
        embedder=None,
        embedding_model_id: str = DEFAULT_MODEL_ID,
        embedding_model_path: str | Path = DEFAULT_MODEL_PATH,
    ) -> None:
        if not isinstance(top_k, int) or isinstance(top_k, bool) or top_k <= 0:
            raise ValueError("RAG top_k must be a positive integer.")
        if relevance_threshold is not None and (
            not isinstance(relevance_threshold, (int, float))
            or isinstance(relevance_threshold, bool)
            or not math.isfinite(relevance_threshold)
            or not -1.0 <= relevance_threshold <= 1.0
        ):
            raise ValueError(
                "RAG relevance_threshold must be between -1 and 1 or None."
            )
        self.top_k = top_k
        self.relevance_threshold = relevance_threshold
        self.enable_inference = enable_inference

        default_documents = (
            Path(__file__).resolve().parents[1] / "data" / "documents"
        )
        self.loader = DocumentLoader(documents_path or default_documents)
        self.chunker = TextChunker()
        self.embedding_model_id = embedding_model_id
        self.embedding_model_path = Path(embedding_model_path).expanduser()
        self.embedder = embedder
        self.store: VectorStore | None = None
        self.retriever: Retriever | None = None
        self.documents: list[dict] = []
        self.chunks: list[dict] = []
        self._initialized = False
        self._initialization_error: Exception | None = None
        self._initialization_lock = threading.Lock()
        self.last_retrieval_diagnostics = {
            "candidate_count": 0,
            "returned_count": 0,
            "filtered_count": 0,
            "relevance_filter_removed_results": False,
        }

    @property
    def embedding_dimension(self) -> int | None:
        if self.store is None:
            return None
        return self.store.dimension

    @property
    def indexed_vector_count(self) -> int:
        if self.store is None:
            return 0
        return self.store.vector_count

    def _ensure_initialized(self) -> None:
        if self._initialized:
            return
        with self._initialization_lock:
            if self._initialized:
                return
            if self._initialization_error is not None:
                raise RAGRetrievalError(
                    f"RAG retrieval initialization previously failed: "
                    f"{self._initialization_error}"
                ) from self._initialization_error
            if self.retriever is not None:
                self._initialized = True
                return
            try:
                self.initialize()
            except Exception as exc:
                self.store = None
                self.retriever = None
                self._initialization_error = exc
                raise RAGRetrievalError(
                    f"RAG retrieval initialization failed: {exc}"
                ) from exc
            self._initialized = True

    def initialize(self) -> None:
        if self.embedder is None:
            self.embedder = Embedder(
                model_name=self.embedding_model_id,
                model_path=self.embedding_model_path,
            )

        documents = self.loader.load()
        chunks = []
        for document in documents:
            chunks.extend(
                self.chunker.chunk(
                    document["content"],
                    metadata=document,
                )
            )
        self.documents = documents
        self.chunks = chunks

        if chunks:
            vectors = self.embedder.encode(
                [chunk["content"] for chunk in chunks]
            )
            if getattr(vectors, "ndim", None) != 2:
                raise ValueError(
                    "RAG embedder must return a two-dimensional vector array."
                )
            if vectors.shape[0] != len(chunks):
                raise ValueError(
                    "RAG embedder must return one vector per text chunk."
                )
            if vectors.shape[1] <= 0:
                raise ValueError("RAG embedding dimension must be positive.")
            store = VectorStore(int(vectors.shape[1]))
            store.add(vectors, chunks)
            if store.vector_count != len(chunks):
                raise ValueError(
                    "RAG vector count must match the number of indexed chunks."
                )
        else:
            store = VectorStore(1)

        self.store = store
        self.retriever = Retriever(
            store=store,
            embedder=self.embedder,
        )

    def retrieve(
        self,
        query: str,
        k: int | None = None,
    ) -> list[dict]:
        if not isinstance(query, str):
            raise ValueError("Retrieval query must be a string.")
        if not query.strip():
            self.last_retrieval_diagnostics = {
                "candidate_count": 0,
                "returned_count": 0,
                "filtered_count": 0,
                "relevance_filter_removed_results": False,
            }
            return []
        top_k = self.top_k if k is None else k
        if not isinstance(top_k, int) or isinstance(top_k, bool) or top_k <= 0:
            raise ValueError("Retrieval top_k must be a positive integer.")

        self._ensure_initialized()
        if self.retriever is None:
            raise RAGRetrievalError("RAG retriever was not initialized.")
        results = self.retriever.retrieve(query, k=top_k)
        candidate_count = len(results)
        if self.relevance_threshold is not None:
            results = [
                result
                for result in results
                if result.get("score", -1.0) >= self.relevance_threshold
            ]
        filtered_count = candidate_count - len(results)
        self.last_retrieval_diagnostics = {
            "candidate_count": candidate_count,
            "returned_count": len(results),
            "filtered_count": filtered_count,
            "relevance_filter_removed_results": filtered_count > 0,
        }
        return results

    @staticmethod
    def generate_answer(
        question: str,
        retrieved_chunks: list[dict],
        model_gateway,
        *,
        operational_context: str | None = None,
    ) -> str:
        if not retrieved_chunks:
            return NO_RELEVANT_CONTEXT
        prompt = PromptBuilder.build(
            question,
            retrieved_chunks,
            operational_context=operational_context,
        )
        try:
            answer = model_gateway.generate(
                prompt,
                max_new_tokens=256,
                do_sample=False,
            )
        except Exception as exc:
            raise RAGGenerationError(
                f"RAG generation failed using the configured model provider: {exc}"
            ) from exc
        if not isinstance(answer, str) or not answer.strip():
            raise RAGGenerationError(
                "RAG generation failed: the configured provider returned no text."
            )

        sources = []
        seen_sources = set()
        for item in retrieved_chunks:
            source = item.get("source", "unknown")
            section = item.get("title", "unknown")
            citation = (source, section)
            if citation not in seen_sources:
                seen_sources.add(citation)
                sources.append(f"- {source} — {section}")
        return f"{answer.strip()}\n\nSources:\n" + "\n".join(sources)

    def answer(
        self,
        question: str,
        model_gateway,
        *,
        k: int | None = None,
        operational_context: str | None = None,
    ) -> str:
        try:
            retrieved = self.retrieve(question, k=k)
        except Exception as exc:
            if isinstance(exc, RAGRetrievalError):
                raise
            raise RAGRetrievalError(f"RAG retrieval failed: {exc}") from exc
        return self.generate_answer(
            question,
            retrieved,
            model_gateway,
            operational_context=operational_context,
        )

    def ask(self, question: str, model_gateway=None) -> str:
        """Compatibility spelling for grounded answering through ModelGateway."""
        return self.answer(question, model_gateway)
