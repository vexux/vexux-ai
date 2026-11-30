"""Initialize and report local policy RAG readiness and retrieval quality."""

from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path
import re

from apps.fraud.demo import FRAUD_KNOWLEDGE_DIR
from core.config import get_config
from rag.embedder import Embedder
from rag.pipeline import RAGPipeline, RAGRetrievalError


def _dependency_installed(module_name: str) -> bool:
    try:
        return importlib.util.find_spec(module_name) is not None
    except (ImportError, ValueError):
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Inspect local policy RAG initialization and retrieval."
    )
    parser.add_argument(
        "--query",
        default="What should an investigator consider when customers share a device?",
        help="Policy retrieval query (not customer evidence).",
    )
    parser.add_argument("--top-k", type=int, default=3)
    args = parser.parse_args(argv)
    if args.top_k < 1:
        parser.error("--top-k must be positive.")
    if re.search(r"\bC\d+\b", args.query, re.IGNORECASE):
        parser.error("RAG diagnostics accept policy queries, not customer IDs.")

    config = get_config()
    model_path = Path(config.rag_embedding_model_path).expanduser()
    pipeline = RAGPipeline(
        top_k=args.top_k,
        documents_path=FRAUD_KNOWLEDGE_DIR,
        enable_inference=False,
        embedding_model_id=config.rag_embedding_model_id,
        embedding_model_path=model_path,
    )

    print(f"Embedding model identifier: {config.rag_embedding_model_id}")
    print(f"Configured local model path: {model_path}")
    dependencies = {
        "sentence_transformers": _dependency_installed("sentence_transformers"),
        "torch": _dependency_installed("torch"),
        "faiss": _dependency_installed("faiss"),
    }
    for module_name, installed in dependencies.items():
        print(f"Dependency {module_name}: {'installed' if installed else 'MISSING'}")
    files_present = Embedder.model_files_present(model_path)
    print(f"Model files present: {files_present}")
    print("Embedding model can initialize: checking...")

    try:
        pipeline._ensure_initialized()
    except RAGRetrievalError as exc:
        print("Embedding model can initialize: False")
        print(f"Initialization error: {exc}")
        print("Embedding dimensions: unavailable")
        print(f"Loaded policy documents: {len(pipeline.documents)}")
        print(f"Generated chunks: {len(pipeline.chunks)}")
        print(f"Vectors indexed: {pipeline.indexed_vector_count}")
        print(f"Retrieval query: {args.query}")
        print(f"Top-k requested: {args.top_k}")
        print("Retrieval status: not run because embedding initialization failed.")
        return 2

    print(
        "Embedding model initialized: "
        f"{pipeline.embedder is not None and pipeline.embedder.model is not None}"
    )
    print(f"Embedding dimensions: {pipeline.embedding_dimension}")
    print(f"Loaded policy documents: {len(pipeline.documents)}")
    print(f"Generated chunks: {len(pipeline.chunks)}")
    print(f"Vectors indexed: {pipeline.indexed_vector_count}")
    print(f"Retrieval query: {args.query}")
    try:
        results = pipeline.retrieve(args.query, k=args.top_k)
    except Exception as exc:
        print(f"Retrieval failed: {exc}")
        return 3

    diagnostics = pipeline.last_retrieval_diagnostics
    print(f"Candidates before relevance filtering: {diagnostics['candidate_count']}")
    print(f"Results removed by relevance filtering: {diagnostics['filtered_count']}")
    print(
        "Relevance filtering removed results: "
        f"{diagnostics['relevance_filter_removed_results']}"
    )
    if not results:
        print("No sufficiently relevant policy context found.")
        return 1
    for rank, result in enumerate(results, start=1):
        print(
            f"Top {rank}: score={result['score']:.4f}; "
            f"source={result.get('source', 'unknown')}; "
            f"section={result.get('title', 'unknown')}; "
            f"chunk={result.get('chunk_index', 'unknown')}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
