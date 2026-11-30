import core.composition as composition
from core.contracts.identity import SecurityContext
from core.config import get_config


def test_fake_composition_does_not_enable_local_rag_inference(monkeypatch):
    monkeypatch.setenv("MODEL_PROVIDER", "fake")
    calls = []

    class StubRAG:
        def __init__(self, **kwargs):
            calls.append(kwargs)

    monkeypatch.setattr(composition, "RAGPipeline", StubRAG)
    composition.create_agent()

    assert calls == [
        {
            "enable_inference": False,
            "embedding_model_id": "BAAI/bge-small-en-v1.5",
            "embedding_model_path": get_config().rag_embedding_model_path,
        }
    ]


def test_security_context_actor_id_is_used_by_agent(monkeypatch):
    monkeypatch.setenv("MODEL_PROVIDER", "fake")
    from apps.fraud.demo import create_demo_agent

    with create_demo_agent() as agent:
        result = agent.run(
            "Am I allowed to access customer_graph?",
            security_context=SecurityContext(actor_id="investigator"),
        )

    assert result.output == "customer_graph -> ALLOWED"
