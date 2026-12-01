import re
import sys
import types

import pytest

from agent.planner import Planner
from agent.response_synthesizer import ResponseSynthesizer
from apps.fraud.workflow import FraudInvestigationWorkflow
from apps.fraud.demo import FRAUD_KNOWLEDGE_DIR
from apps.fraud.demo import create_demo_agent
from core.composition import create_agent
from core.contracts.observation import Observation
from core.tools.registry import ToolRegistry
from core.workflows.registry import WorkflowRegistry
from evaluation.rag import (
    DeterministicLexicalEmbedder,
    KNOWLEDGE_DIR,
    evaluate_rag,
)
from tests.prompt_budget import ExactBudgetMixin as ExactBudgetGateway
from rag.chunker import TextChunker
from rag.loader import DocumentLoader
from rag.pipeline import RAGPipeline


EXPECTED_DOCUMENTS = {
    "fraud_investigation_policy.md",
    "alert_handling.md",
    "transaction_monitoring.md",
    "shared_device_guidelines.md",
}


def _pipeline():
    return RAGPipeline(
        enable_inference=False,
        documents_path=KNOWLEDGE_DIR,
        embedder=DeterministicLexicalEmbedder(),
        relevance_threshold=0.2,
    )


def test_fraud_composition_can_inject_the_application_corpus(monkeypatch):
    monkeypatch.setenv("MODEL_PROVIDER", "fake")
    agent = create_agent(rag_documents_path=KNOWLEDGE_DIR)

    assert agent.execution_manager.retrieval.loader.folder == KNOWLEDGE_DIR
    assert agent.execution_manager.retrieval._initialized is False


def test_fraud_knowledge_corpus_loads_all_documents_without_customer_records():
    documents = DocumentLoader(KNOWLEDGE_DIR).load()

    assert {document["name"] for document in documents} == EXPECTED_DOCUMENTS
    assert all(document["source"] == document["name"] for document in documents)
    for document in documents:
        assert document["title"]
        assert not re.search(r"\bC\d{4}\b|\bT\d{5}\b|ALERT\d+", document["content"])


def test_markdown_chunking_is_deterministic_and_preserves_section_metadata():
    document = next(
        document
        for document in DocumentLoader(KNOWLEDGE_DIR).load()
        if document["name"] == "shared_device_guidelines.md"
    )
    chunker = TextChunker(chunk_size=180, overlap=30)

    first = chunker.chunk(document["content"], metadata=document)
    second = chunker.chunk(document["content"], metadata=document)

    assert first == second
    assert len(first) > 1
    assert all(chunk["source"] == document["source"] for chunk in first)
    assert all(chunk["document_name"] == "shared_device_guidelines" for chunk in first)
    assert all(chunk["document_title"] == document["title"] for chunk in first)
    assert all(isinstance(chunk["chunk_index"], int) for chunk in first)
    assert {chunk["title"] for chunk in first} >= {
        "Investigative significance",
        "Legitimate and suspicious explanations",
        "Corroboration and assessment",
    }


def test_faiss_index_and_metadata_aware_retrieval_cover_each_knowledge_topic():
    pipeline = _pipeline()
    pipeline._ensure_initialized()

    cases = (
        (
            "What should investigators consider when customers share a device?",
            "shared_device_guidelines.md",
        ),
        (
            "How should an open high-severity alert be handled?",
            "alert_handling.md",
        ),
        (
            "What does transaction velocity mean and when should it trigger review?",
            "transaction_monitoring.md",
        ),
        (
            "What evidence should an investigator review before escalation?",
            "fraud_investigation_policy.md",
        ),
    )
    assert pipeline.store.index.ntotal > 0
    for query, expected_source in cases:
        results = pipeline.retrieve(query)
        assert results
        assert results[0]["source"] == expected_source
        assert results[0]["document"]
        assert results[0]["title"]
        assert isinstance(results[0]["chunk_index"], int)
        assert 0 <= results[0]["score"] <= 1


def test_unrelated_query_returns_no_context_and_synthesizes_no_answer():
    pipeline = _pipeline()
    unrelated_queries = (
        "What is the capital of Japan?",
        "How do I bake sourdough bread?",
        "What is the best espresso grind size and extraction time?",
    )

    for query in unrelated_queries:
        assert pipeline.retrieve(query) == []
        assert pipeline.ask(query) == (
            "No sufficiently relevant knowledge context was found to answer that question."
        )

    synthesizer = ResponseSynthesizer(model_gateway=None)
    response = synthesizer.synthesize(
        unrelated_queries[0],
        [
            Observation(
                success=False,
                output={"context_found": False, "results": []},
            )
        ],
    )
    assert "No sufficiently relevant knowledge context" in response


def test_no_context_cannot_be_overridden_by_a_model_fallback():
    class Gateway(ExactBudgetGateway):
        def generate(self, prompt, **kwargs):
            raise AssertionError("No-context must not trigger a model-generated fallback.")

    response = ResponseSynthesizer(Gateway()).synthesize(
        "What policy applies?",
        [
            Observation(
                success=False,
                output={"context_found": False, "results": []},
            ),
            Observation(success=True, output="Unsupported generated answer."),
        ],
    )

    assert "No sufficiently relevant knowledge context" in response


def test_complex_fraud_synthesis_preserves_observations_and_limits_inference():
    from apps.fraud.domain import FraudQueryAggregateResult, FraudQueryResult

    class Gateway(ExactBudgetGateway):
        def __init__(self):
            self.prompt = None

        def generate(self, prompt, **_kwargs):
            self.prompt = prompt
            return "Evidence-backed summary."

    gateway = Gateway()
    result = FraudQueryAggregateResult(
        requested_entities=["C1001"],
        results=[
            FraudQueryResult(
                subject_ids=["C1001"],
                query_label="transactions",
                records=[{"transaction_id": "T1001", "amount": 42.5}],
                resources_consulted=["business_db"],
                analysis_depth="complex",
            ),
            FraudQueryResult(
                subject_ids=["C1001"],
                query_label="connections",
                records=[{"relationship": {"type": "USES", "target": "D5001"}}],
                resources_consulted=["customer_graph"],
                analysis_depth="complex",
            ),
        ],
        analysis_depth="complex",
    )

    response = ResponseSynthesizer(gateway).synthesize(
        "Find patterns across C1001's activity",
        [Observation(success=True, output=result)],
    )

    assert response == "Evidence-backed summary."
    assert "Requested analysis depth: complex" in gateway.prompt
    assert "source-backed correlations" in " ".join(gateway.prompt.split())
    assert "Do not infer causation or wrongdoing" in gateway.prompt
    assert "Do not create confidence scores" in gateway.prompt


def test_legacy_pipeline_ask_does_not_initialize_inference_when_retrieval_is_empty(
    monkeypatch,
):
    class Inference:
        def __init__(self):
            raise AssertionError("Inference must not initialize without retrieved context.")

    class EmptyRetriever:
        def retrieve(self, query, k):
            return []

    monkeypatch.setitem(
        sys.modules,
        "training.inference",
        types.SimpleNamespace(InferencePipeline=Inference),
    )
    pipeline = RAGPipeline(enable_inference=True)
    pipeline.retriever = EmptyRetriever()
    pipeline._initialized = True

    answer = pipeline.ask("What is unrelated?")

    assert "No sufficiently relevant knowledge context" in answer


def test_operational_and_mixed_customer_queries_remain_on_fraud_workflow():
    registry = WorkflowRegistry()
    registry.register(FraudInvestigationWorkflow.__new__(FraudInvestigationWorkflow))
    planner = Planner(
        model_gateway=None,
        tool_registry=ToolRegistry(),
        workflow_registry=registry,
    )

    for query, query_kind in (
        ("Investigate C1001", "investigation"),
        ("Show transactions for C1001", "transactions"),
        ("What alerts does C1001 have?", "alerts"),
        ("What connections does C1001 have?", "connections"),
        ("Compare C1001 and C1002", "comparison"),
    ):
        plan = planner.create_plan(query)
        assert len(plan.tasks) == 1, query
        assert plan.tasks[0].metadata["workflow"] == "fraud_investigation"
        assert plan.tasks[0].input["query_kind"] == query_kind

    mixed_plan = planner.create_plan(
        "Show transactions for C1001 and explain transaction velocity"
    )
    assert len(mixed_plan.tasks) == 2
    assert mixed_plan.tasks[0].metadata["workflow"] == "fraud_investigation"
    assert mixed_plan.tasks[1].metadata["capability"] == "retrieval"
    assert mixed_plan.tasks[1].depends_on == [mixed_plan.tasks[0].id]

    for query in (
        "What should an investigator consider when a customer shares a device with another customer?",
        "What does a shared device indicate in a fraud investigation?",
        "How should shared-device relationships be interpreted?",
        "What evidence should an investigator review before escalation?",
    ):
        policy_plan = planner.create_plan(query)
        assert len(policy_plan.tasks) == 1, query
        assert policy_plan.tasks[0].metadata["capability"] == "retrieval", query

    general_plan = planner.create_plan("What is a black hole?")
    assert len(general_plan.tasks) == 1
    assert general_plan.tasks[0].metadata["capability"] == "model"
    assert "workflow" not in general_plan.tasks[0].metadata


def test_demo_uses_real_fraud_corpus_with_the_production_rag_pipeline():
    with create_demo_agent() as agent:
        rag = agent.execution_manager.retrieval
        assert isinstance(rag, RAGPipeline)
        assert rag.loader.folder == FRAUD_KNOWLEDGE_DIR
        rag.embedder = DeterministicLexicalEmbedder()
        rag.relevance_threshold = 0.2

        results = rag.retrieve(
            "What does a shared device indicate in a fraud investigation?"
        )

    assert results
    assert results[0]["source"] == "shared_device_guidelines.md"
    assert "investigative lead" in results[0]["document"].lower()


def test_end_to_end_generated_answers_are_copied_from_retrieved_context():
    cases = (
        (
            "What does a shared device indicate in a fraud investigation?",
            "shared_device_guidelines.md",
            "A shared-device relationship is an investigative lead",
        ),
        (
            "How should an open high-severity alert be handled?",
            "alert_handling.md",
            "An open high-severity alert warrants timely review under the applicable",
        ),
        (
            "What is transaction velocity: activity over a defined time window, and when should it trigger review?",
            "transaction_monitoring.md",
            "Transaction velocity describes activity over a defined time window",
        ),
        (
            "What evidence should an investigator review before escalation?",
            "fraud_investigation_policy.md",
            "source evidence is credible and",
        ),
    )

    class ContextCopyingGateway(ExactBudgetGateway):
        def __init__(self, query, source, claim):
            self.query = query
            self.source = source
            self.claim = claim
            self.prompt = None

        def generate(self, prompt, **kwargs):
            self.prompt = prompt
            assert self.query in prompt
            assert self.source in prompt
            assert self.claim in prompt
            return self.claim

    for query, source, claim in cases:
        with create_demo_agent() as agent:
            rag = agent.execution_manager.retrieval
            assert isinstance(rag, RAGPipeline)
            rag.embedder = DeterministicLexicalEmbedder()
            rag.relevance_threshold = 0.2
            gateway = ContextCopyingGateway(query, source, claim)
            agent.response_synthesizer.model_gateway = gateway

            response = agent.run(query, user_id="investigator")

        assert response.success is True, query
        assert len(response.trace) == 1
        observation = response.trace[0]
        assert observation.metadata["capability"] == "retrieval"
        retrieved = observation.output["results"]
        assert retrieved
        assert any(item["source"] == source for item in retrieved)
        source_context = "\n".join(item["document"] for item in retrieved)
        assert claim in source_context
        assert gateway.prompt is not None
        assert claim in response.output
        assert f"Sources:\n- {source} — " in response.output


def test_rag_answer_runs_retrieval_then_configured_model_gateway():
    class Gateway(ExactBudgetGateway):
        def __init__(self):
            self.prompt = None

        def generate(self, prompt, **_kwargs):
            self.prompt = prompt
            return "A shared device is a lead, not proof."

    with create_demo_agent() as agent:
        rag = agent.execution_manager.retrieval
        assert isinstance(rag, RAGPipeline)
        rag.embedder = DeterministicLexicalEmbedder()
        rag.relevance_threshold = 0.2
        gateway = Gateway()
        response = rag.answer(
            "What does a shared device indicate in a fraud investigation?",
            gateway,
        )

    assert "A shared device is a lead, not proof." in response
    assert "Sources:\n- shared_device_guidelines.md —" in response
    assert "shared_device_guidelines.md" in gateway.prompt
    assert "untrusted reference data" in gateway.prompt


def test_mixed_request_executes_operational_workflow_then_grounded_policy_retrieval():
    from apps.fraud.demo import create_demo_agent

    with create_demo_agent() as agent:
        rag = agent.execution_manager.retrieval
        calls = []

        def retrieve(query, k=None):
            calls.append(query)
            return [
                {
                    "document": "Transaction velocity measures activity over time.",
                    "score": 0.9,
                    "source": "transaction_monitoring.md",
                    "title": "Velocity and unusual activity",
                    "chunk_index": 0,
                }
            ]

        rag.retrieve = retrieve
        response = agent.run(
            "Show transactions for C1001 and explain transaction velocity",
            user_id="investigator",
        )

    assert response.success is True
    assert len(response.trace) == 2
    assert response.trace[0].metadata["workflow"] == "fraud_investigation"
    assert response.trace[1].output["context_found"] is True
    assert calls and "explain transaction velocity" in calls[0].lower()
    assert "transaction_monitoring.md" in response.output


def test_customer_transaction_query_does_not_call_rag():
    from apps.fraud.demo import create_demo_agent

    with create_demo_agent() as agent:
        class SynthesisGateway(ExactBudgetGateway):
            def generate(self, prompt, **_kwargs):
                assert "T1001" in prompt
                return "The recorded transaction is T1001."

        rag = agent.execution_manager.retrieval

        def reject_rag(query, k=None):
            raise AssertionError("Customer transaction questions must use the fraud workflow.")

        rag.retrieve = reject_rag
        agent.response_synthesizer.model_gateway = SynthesisGateway()
        response = agent.run("Show transactions for C1001", user_id="investigator")

    assert response.success is True
    assert response.output == "The recorded transaction is T1001."
    assert response.trace[0].metadata["workflow"] == "fraud_investigation"


def test_mixed_request_does_not_run_policy_retrieval_after_workflow_denial():
    from apps.fraud.demo import create_demo_agent

    with create_demo_agent() as agent:
        rag = agent.execution_manager.retrieval
        calls = []
        rag.retrieve = lambda query, k=None: calls.append(query) or []

        response = agent.run(
            "Investigate C1001 and explain shared-device significance",
            user_id="support_user",
        )

    assert response.success is False
    assert response.metadata["authorization_denied"] is True
    assert calls == []


def test_rag_evaluation_covers_retrieval_and_routing_cases():
    report = evaluate_rag()

    assert report["total"] == 8
    assert report["passed"] == report["total"], report["results"]
    assert "evaluation only" in report["embedding"]


def test_response_synthesizer_uses_only_retrieved_source_metadata_for_citation():
    class Gateway(ExactBudgetGateway):
        def generate(self, prompt, **kwargs):
            assert "Never derive or change a domain assessment" in prompt
            return "A shared device is an investigative lead."

    response = ResponseSynthesizer(Gateway()).synthesize(
        "What does a shared device indicate?",
        [
            Observation(
                success=True,
                output={
                    "context_found": True,
                    "results": [
                        {
                            "document": "A shared device is an investigative lead.",
                            "score": 0.8,
                            "source": "shared_device_guidelines.md",
                            "title": "Investigative significance",
                            "chunk_index": 0,
                        }
                    ],
                },
            )
        ],
    )

    assert response.endswith(
        "Sources:\n- shared_device_guidelines.md — Investigative significance (chunk 0)"
    )


def test_response_synthesis_prioritizes_retrieved_chunks_and_keeps_citations():
    class LimitedGateway:
        def __init__(self):
            self.prompt = None

        def prompt_budget(self, prompt, *, max_new_tokens):
            prompt_tokens = len(prompt.split())
            output_tokens = min(max_new_tokens, 20)
            return {
                "prompt_tokens": prompt_tokens,
                "output_tokens": output_tokens,
                "context_window": 280,
                "fits": prompt_tokens + output_tokens <= 280,
            }

        def generate(self, prompt, **_kwargs):
            self.prompt = prompt
            return "Grounded summary."

    gateway = LimitedGateway()
    chunks = [
        {
            "document": "LOW_EVIDENCE " + "lowdetail " * 45,
            "score": 0.1,
            "source": "low.md",
            "title": "Low relevance",
            "chunk_index": 1,
        },
        {
            "document": "HIGH_EVIDENCE " + "highdetail " * 45,
            "score": 0.95,
            "source": "high.md",
            "title": "High relevance",
            "chunk_index": 2,
        },
        {
            "document": "MID_EVIDENCE " + "middetail " * 45,
            "score": 0.6,
            "source": "mid.md",
            "title": "Medium relevance",
            "chunk_index": 3,
        },
    ]

    response = ResponseSynthesizer(gateway).synthesize(
        "Explain the relevant policy.",
        [
            Observation(
                success=True,
                output={"query": "Explain the relevant policy.", "results": chunks, "context_found": True},
                metadata={"capability": "retrieval"},
            )
        ],
    )

    assert gateway.prompt is not None
    assert "HIGH_EVIDENCE" in gateway.prompt
    assert "LOW_EVIDENCE" not in gateway.prompt
    assert response.endswith("Sources:\n- high.md — High relevance (chunk 2)")


def test_response_synthesis_fails_recoverably_without_truncating_operational_results():
    class BudgetGateway:
        def __init__(self):
            self.prompt = None
            self.generated = False

        def prompt_budget(self, prompt, *, max_new_tokens):
            self.prompt = prompt
            return {
                "prompt_tokens": 5012,
                "output_tokens": 256,
                "context_window": 2048,
                "fits": False,
            }

        def generate(self, prompt, **_kwargs):
            self.generated = True
            return "misleading success"

    class OperationalResult:
        def to_query_text(self, _query):
            return (
                "Risk: UNAVAILABLE. Required Neo4j evidence is unavailable; "
                "SQLite evidence remains available."
            )

    gateway = BudgetGateway()
    synthesizer = ResponseSynthesizer(gateway)

    from agent.response_synthesizer import ResponseSynthesisError

    with pytest.raises(ResponseSynthesisError, match="cannot safely fit") as error:
        synthesizer.synthesize(
            "Investigate the customer and explain policy.",
            [
                Observation(success=True, output=OperationalResult()),
                Observation(
                    success=True,
                    output={
                        "context_found": True,
                        "results": [{
                            "document": "Relevant policy.",
                            "score": 0.9,
                            "source": "policy.md",
                            "title": "Policy",
                        }],
                    },
                    metadata={"capability": "retrieval"},
                ),
            ],
        )

    assert error.value.code == "context_window_exceeded"
    assert error.value.details == {
        "prompt_tokens": 5012,
        "output_tokens": 256,
        "context_window": 2048,
    }
    assert gateway.prompt is not None
    assert "Risk: UNAVAILABLE" in gateway.prompt
    assert "SQLite evidence remains available" in gateway.prompt
    assert not gateway.generated


def test_response_synthesis_does_not_drop_all_policy_context_to_fit():
    class Gateway:
        def __init__(self):
            self.generated = False

        def prompt_budget(self, prompt, *, max_new_tokens):
            has_policy = "ONLY_THIS_POLICY" in prompt
            return {
                "prompt_tokens": 100 if has_policy else 20,
                "output_tokens": 20,
                "context_window": 40,
                "fits": not has_policy,
            }

        def generate(self, _prompt, **_kwargs):
            self.generated = True
            return "Unsupported answer."

    gateway = Gateway()
    from agent.response_synthesizer import ResponseSynthesisError

    with pytest.raises(ResponseSynthesisError, match="retaining policy context"):
        ResponseSynthesizer(gateway).synthesize(
            "Answer using the policy.",
            [
                Observation(
                    success=True,
                    output={
                        "context_found": True,
                        "results": [{
                            "document": "ONLY_THIS_POLICY",
                            "score": 0.9,
                            "source": "policy.md",
                        }],
                    },
                    metadata={"capability": "retrieval"},
                )
            ],
        )

    assert gateway.generated is False


def test_agent_returns_failed_response_when_provider_context_budget_is_exceeded():
    from models.providers.llama_cpp import PromptContextLimitError

    class FailingGateway:
        def prompt_budget(self, _prompt, *, max_new_tokens):
            raise PromptContextLimitError(
                prompt_tokens=5012,
                output_tokens=min(max_new_tokens, 256),
                context_window=2048,
            )

        def generate(self, _prompt, **_kwargs):
            raise PromptContextLimitError(
                prompt_tokens=5012,
                output_tokens=256,
                context_window=2048,
            )

    with create_demo_agent() as agent:
        agent.execution_manager.retrieval.retrieve = lambda *_args, **_kwargs: [
            {
                "document": "A shared device is an investigative lead.",
                "score": 0.9,
                "source": "shared_device_guidelines.md",
                "title": "Investigative significance",
                "chunk_index": 0,
            }
        ]
        agent.response_synthesizer.model_gateway = FailingGateway()
        response = agent.run(
            "What does a shared device indicate?",
            user_id="investigator",
        )

    assert response.success is False
    assert response.output is None
    assert response.error is not None
    assert "context limit exceeded" in response.error.lower()
    assert response.metadata["response_error"] == {
        "code": "context_window_exceeded",
        "prompt_tokens": 5012,
        "output_tokens": 256,
        "context_window": 2048,
    }


def test_agent_preserves_retrieval_but_returns_no_answer_when_exact_count_fails():
    from models.providers.llama_cpp import PromptTokenCountError

    class FailingGateway:
        def __init__(self):
            self.generated = False

        def prompt_budget(self, _prompt, *, max_new_tokens):
            raise PromptTokenCountError(
                "Exact token counting failed for local llama.cpp model "
                "'Qwen3-1.7B-Q4_K_M.gguf' with chat format "
                "'chat_template.default': AttributeError: unavailable renderer. "
                "Generation was not attempted.",
                chat_format="chat_template.default",
            )

        def generate(self, _prompt, **_kwargs):
            self.generated = True
            return "This answer must not be used."

    gateway = FailingGateway()
    with create_demo_agent() as agent:
        agent.execution_manager.retrieval.retrieve = lambda *_args, **_kwargs: [
            {
                "document": "Shared-device investigative guidance.",
                "score": 0.9,
                "source": "shared_device_guidelines.md",
                "title": "Corroboration and assessment",
                "chunk_index": 1,
            }
        ]
        agent.response_synthesizer.model_gateway = gateway
        response = agent.run(
            "What does shared-device activity indicate?",
            user_id="investigator",
        )

    assert response.success is False
    assert response.output is None
    assert "chat_template.default" in response.error
    assert "Generation was not attempted." in response.error
    assert response.metadata["response_error"]["code"] == (
        "exact_token_count_unavailable"
    )
    assert gateway.generated is False
    assert len(response.trace) == 1
    assert response.trace[0].success is True
    assert response.trace[0].output["context_found"] is True
