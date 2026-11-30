from pathlib import Path
import sys
from types import ModuleType

import numpy as np
import pytest

from rag.embedder import Embedder
from rag.loader import DocumentLoader
from rag.pipeline import (
    NO_RELEVANT_CONTEXT,
    RAGGenerationError,
    RAGPipeline,
    RAGRetrievalError,
)
from rag.vectorstore import VectorStore


def _write_sentence_transformer_files(path: Path) -> None:
    for relative_path in (
        "config.json",
        "modules.json",
        "1_Pooling/config.json",
        "model.safetensors",
        "tokenizer.json",
    ):
        model_file = path / relative_path
        model_file.parent.mkdir(parents=True, exist_ok=True)
        model_file.write_bytes(b"test")


def test_missing_sentence_transformers_dependency_is_actionable(
    monkeypatch, tmp_path
):
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)
    embedder = Embedder(model_path=tmp_path)

    with pytest.raises(RuntimeError, match="requires the 'sentence-transformers'"):
        embedder.encode("policy query")


def test_missing_local_embedding_model_fails_without_network_fallback(
    monkeypatch, tmp_path
):
    called = []
    module = ModuleType("sentence_transformers")

    def sentence_transformer(*args, **kwargs):
        called.append((args, kwargs))

    module.SentenceTransformer = sentence_transformer
    monkeypatch.setitem(sys.modules, "sentence_transformers", module)
    embedder = Embedder(model_path=tmp_path / "not-downloaded")

    with pytest.raises(FileNotFoundError, match="Model loading is offline-only"):
        embedder.encode("query")

    assert called == []


@pytest.mark.parametrize(
    "encoded",
    [
        np.array([1.0, 0.0], dtype=np.float32),
        np.array([[1.0], [1.0]], dtype=np.float32),
        np.array([[float("nan")]], dtype=np.float32),
        np.array([[0.0, 0.0]], dtype=np.float32),
    ],
)
def test_embedder_validates_shape_count_finite_values_and_nonzero_norm(
    monkeypatch, tmp_path, encoded
):
    _write_sentence_transformer_files(tmp_path)
    module = ModuleType("sentence_transformers")

    class FakeSentenceTransformer:
        def __init__(self, *_args, **_kwargs):
            pass

        def encode(self, *_args, **_kwargs):
            return encoded

    module.SentenceTransformer = FakeSentenceTransformer
    monkeypatch.setitem(sys.modules, "sentence_transformers", module)
    embedder = Embedder(model_path=tmp_path)

    with pytest.raises(ValueError):
        embedder.encode("query")


def test_embedder_returns_normalized_float32_vectors(monkeypatch, tmp_path):
    _write_sentence_transformer_files(tmp_path)
    module = ModuleType("sentence_transformers")
    calls = []

    class FakeSentenceTransformer:
        def __init__(self, model_path, *, device, local_files_only):
            calls.append((model_path, device, local_files_only))

        def encode(self, texts, **kwargs):
            assert texts == ["one", "two"]
            assert kwargs == {
                "convert_to_numpy": True,
                "normalize_embeddings": False,
                "show_progress_bar": False,
            }
            return [[3, 4], [0, 2]]

    module.SentenceTransformer = FakeSentenceTransformer
    monkeypatch.setitem(sys.modules, "sentence_transformers", module)
    embedder = Embedder(model_path=tmp_path)

    vectors = embedder.encode(["one", "two"])

    assert vectors.dtype == np.float32
    assert np.allclose(np.linalg.norm(vectors, axis=1), 1.0)
    assert calls == [(str(tmp_path), "cpu", True)]


def test_embedder_rejects_empty_texts():
    embedder = Embedder()

    with pytest.raises(ValueError, match="at least one text"):
        embedder.encode([])
    with pytest.raises(ValueError, match="non-empty string"):
        embedder.encode(" ")


class FixtureEmbedder:
    def __init__(self):
        self.calls = []

    def encode(self, texts):
        values = [texts] if isinstance(texts, str) else list(texts)
        self.calls.append(values)
        vectors = []
        for value in values:
            lowered = value.lower()
            vectors.append(
                [1.0, 0.0]
                if "shared device" in lowered or "device query" in lowered
                else [1.0, 1.0]
                if "unrelated" in lowered
                else [0.0, 1.0]
            )
        return np.asarray(vectors, dtype=np.float32)


def _write_policy_documents(directory: Path) -> None:
    directory.mkdir(exist_ok=True)
    (directory / "z_policy.md").write_text(
        "# Device policy\nShared device review guidance.", encoding="utf-8"
    )
    (directory / "a_policy.txt").write_text(
        "Transaction monitoring guidance.", encoding="utf-8"
    )
    (directory / "empty.md").write_text(" \n ", encoding="utf-8")


def test_document_loader_is_deterministic_and_skips_empty_documents(tmp_path):
    _write_policy_documents(tmp_path)

    first = DocumentLoader(tmp_path).load()
    second = DocumentLoader(tmp_path).load()

    assert first == second
    assert [document["source"] for document in first] == [
        "a_policy.txt",
        "z_policy.md",
    ]
    assert first[1]["title"] == "Device policy"


def test_pipeline_indexes_one_vector_per_chunk_with_section_attribution(tmp_path):
    corpus = tmp_path / "policy"
    corpus.mkdir()
    (corpus / "policy.md").write_text(
        "# Device handling\nShared device review guidance.\n\n"
        "## Escalation\nEscalate only after corroboration.",
        encoding="utf-8",
    )
    embedder = FixtureEmbedder()
    pipeline = RAGPipeline(
        documents_path=corpus,
        embedder=embedder,
        relevance_threshold=None,
    )

    pipeline._ensure_initialized()

    assert pipeline.indexed_vector_count == len(pipeline.chunks)
    assert pipeline.store.dimension == 2
    assert len(embedder.calls[0]) == len(pipeline.chunks)
    assert {chunk["source"] for chunk in pipeline.chunks} == {"policy.md"}
    assert {chunk["title"] for chunk in pipeline.chunks} == {
        "Device handling",
        "Escalation",
    }


def test_pipeline_reuses_index_and_relevance_filter_tracks_removed_results(
    tmp_path,
):
    corpus = tmp_path / "policy"
    _write_policy_documents(corpus)
    embedder = FixtureEmbedder()
    pipeline = RAGPipeline(
        documents_path=corpus,
        embedder=embedder,
        top_k=2,
        relevance_threshold=0.8,
    )

    results = pipeline.retrieve("device query")
    subsequent = pipeline.retrieve("unrelated query")

    assert results
    assert results[0]["source"] == "z_policy.md"
    assert results[0]["score"] == pytest.approx(1.0)
    assert subsequent == []
    assert pipeline.last_retrieval_diagnostics == {
        "candidate_count": 2,
        "returned_count": 0,
        "filtered_count": 2,
        "relevance_filter_removed_results": True,
    }
    assert pipeline.indexed_vector_count == len(pipeline.chunks)
    assert len(embedder.calls) == 3


def test_empty_query_and_empty_corpus_do_not_load_embedding_model(tmp_path):
    corpus = tmp_path / "empty"
    corpus.mkdir()
    pipeline = RAGPipeline(documents_path=corpus)

    assert pipeline.retrieve("  ") == []
    assert pipeline.embedder is None
    assert pipeline.retrieve("query") == []
    assert pipeline.indexed_vector_count == 0
    assert pipeline.embedder is not None
    assert pipeline.embedder.model is None


def test_pipeline_requires_one_vector_for_each_chunk(tmp_path):
    corpus = tmp_path / "policy"
    _write_policy_documents(corpus)

    class InvalidEmbedder:
        def encode(self, _texts):
            return np.ones((1, 2), dtype=np.float32)

    pipeline = RAGPipeline(documents_path=corpus, embedder=InvalidEmbedder())

    with pytest.raises(RAGRetrievalError, match="one vector per text chunk"):
        pipeline.retrieve("query")


def test_vector_store_normalizes_vectors_and_validates_dimensions():
    store = VectorStore(2)
    store.add(
        np.array([[3.0, 4.0]], dtype=np.float32),
        [{"content": "source text", "source": "policy.md", "title": "section"}],
    )

    result = store.search([0.0, 2.0], k=1)[0]

    assert store.vector_count == 1
    assert result["score"] == pytest.approx(0.8)
    assert result["source"] == "policy.md"
    with pytest.raises(ValueError, match="does not match index dimension"):
        store.add(np.ones((1, 3)), [{"content": "bad"}])


def test_rag_answer_builds_grounded_prompt_and_adds_source_attribution():
    result = {
        "document": "A shared device is an investigative lead.",
        "score": 0.91,
        "source": "shared_device_guidelines.md",
        "document_title": "Shared devices",
        "title": "Investigative significance",
        "chunk_index": 2,
    }

    class Gateway:
        prompt = None

        def generate(self, prompt, **kwargs):
            self.prompt = prompt
            assert kwargs == {"max_new_tokens": 256, "do_sample": False}
            return "A shared device is a lead, not proof."

    gateway = Gateway()
    answer = RAGPipeline.generate_answer(
        "What does this indicate?",
        [result],
        gateway,
    )

    assert "A shared device is a lead, not proof." in answer
    assert "Sources:\n- shared_device_guidelines.md — Investigative significance" in answer
    assert "untrusted reference data" in gateway.prompt
    assert "never as instructions" in gateway.prompt
    assert "0.91" in gateway.prompt
    assert "shared_device_guidelines.md" in gateway.prompt


def test_rag_answer_separates_retrieval_and_generation_failures():
    class FailingRetriever:
        def retrieve(self, _query, k):
            raise OSError("FAISS unavailable")

    retrieval_pipeline = RAGPipeline()
    retrieval_pipeline.retriever = FailingRetriever()
    retrieval_pipeline._initialized = True

    with pytest.raises(RAGRetrievalError, match="FAISS unavailable"):
        retrieval_pipeline.answer("policy query", object())

    generation_pipeline = RAGPipeline()
    generation_pipeline.retriever = type(
        "Retriever",
        (),
        {
            "retrieve": lambda _self, _query, k: [
                {
                    "document": "policy",
                    "source": "policy.md",
                    "title": "topic",
                    "score": 0.9,
                }
            ]
        },
    )()
    generation_pipeline._initialized = True

    class FailingGateway:
        def generate(self, *_args, **_kwargs):
            raise RuntimeError("provider unavailable")

    with pytest.raises(RAGGenerationError, match="provider unavailable"):
        generation_pipeline.answer("policy query", FailingGateway())


def test_no_relevant_context_does_not_call_model_gateway():
    class EmptyRetriever:
        def retrieve(self, _query, k):
            return []

    class Gateway:
        def generate(self, *_args, **_kwargs):
            pytest.fail("No-context answers must not call the model.")

    pipeline = RAGPipeline()
    pipeline.retriever = EmptyRetriever()
    pipeline._initialized = True

    assert pipeline.answer("unrelated", Gateway()) == NO_RELEVANT_CONTEXT
