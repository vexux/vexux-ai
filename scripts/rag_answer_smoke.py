"""Run an explicit policy RAG answer smoke test through ModelGateway."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import os
import re

from apps.fraud.demo import FRAUD_KNOWLEDGE_DIR, create_demo_agent
from core.config import get_config
from rag.pipeline import RAGGenerationError, RAGPipeline, RAGRetrievalError


_SAFE_SYNTHETIC_ENVIRONMENT = {
    "ENABLE_KNOWLEDGE_GRAPH": "0",
    "NEO4J_URI": "",
    "ENABLE_LOCAL_RAG_INFERENCE": "0",
    "PERSISTENT_MEMORY_DB": "",
    "ENABLE_AUTONOMOUS_DELEGATION": "0",
    "SQL_DATABASE_PATH": "",
}


@contextmanager
def _answer_environment():
    provider = get_config().model_provider
    overrides = {
        **_SAFE_SYNTHETIC_ENVIRONMENT,
        "MODEL_PROVIDER": provider,
    }
    previous = {key: os.environ.get(key) for key in overrides}
    os.environ.update(overrides)
    try:
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Test policy retrieval and grounded ModelGateway generation."
    )
    parser.add_argument(
        "question",
        nargs="?",
        default="What should an investigator consider when customers share a device?",
    )
    args = parser.parse_args(argv)
    if re.search(r"\bC\d+\b", args.question, re.IGNORECASE):
        parser.error("RAG answer smoke tests accept policy questions, not customer IDs.")

    with _answer_environment():
        with create_demo_agent(enable_rag=True) as agent:
            pipeline = agent.execution_manager.retrieval
            gateway = agent.planner.model_gateway
            if not isinstance(pipeline, RAGPipeline):
                print("Retrieval failed: policy RAG pipeline is not configured.")
                print("Generation status: NOT ATTEMPTED")
                return 2

            print(f"Provider: {gateway.provider_metadata().get('provider', 'unknown')}")
            print(f"Question: {args.question}")
            try:
                retrieved = pipeline.retrieve(args.question)
            except RAGRetrievalError as exc:
                print(f"Retrieval status: FAILED ({exc})")
                print("Generation status: NOT ATTEMPTED")
                return 3
            except Exception as exc:
                print(f"Retrieval status: FAILED ({exc})")
                print("Generation status: NOT ATTEMPTED")
                return 3

            print(f"Retrieval status: {'SUCCEEDED' if retrieved else 'NO_RELEVANT_CONTEXT'}")
            print(f"Retrieved chunks: {len(retrieved)}")
            if not retrieved:
                print("Generation status: NOT ATTEMPTED")
                print("Answer: No sufficiently relevant knowledge context was found.")
                return 1
            try:
                answer = pipeline.generate_answer(
                    args.question,
                    retrieved,
                    gateway,
                )
            except RAGGenerationError as exc:
                print(f"Generation status: FAILED ({exc})")
                return 4
            print("Generation status: SUCCEEDED")
            print(f"Answer:\n{answer}")
            return 0


if __name__ == "__main__":
    raise SystemExit(main())
