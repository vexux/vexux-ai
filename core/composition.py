import os

from rag.pipeline import RAGPipeline

from core.model_gateway.gateway import ModelGateway, ModelProviderError
from core.tools.registry import ToolRegistry
from core.tools.calculator import CalculatorTool
from core.tools.string_formatter import StringFormatterTool
from core.tools.text_analyzer import TextAnalyzerTool
from core.context.context_manager import ContextManager
from core.knowledge.registry import KnowledgeSourceRegistry
from rag.knowledge_source import RAGKnowledgeSource
from core.policy.default import DefaultPolicy
from core.workflows.registry import WorkflowRegistry
from core.workflows.knowledge_grounded_answer import KnowledgeGroundedAnswerWorkflow

# Optional knowledge graph foundation (Phase 10)
from core.knowledge.graph_registry import KnowledgeGraphRegistry
from core.knowledge.inmemory_graph import InMemoryKnowledgeGraph
from core.knowledge.neo4j_graph import Neo4jKnowledgeGraph
from core.knowledge.sql_source import SQLKnowledgeSource
from core.knowledge.sqlite_backend import SQLiteBackend
from core.knowledge.resource_router import ResourceRouter

from agent.execution_manager import ExecutionManager
from agent.planner import Planner
from agent.agent import Agent

from agent.observer import Observer
from agent.decision import DecisionMaker
from agent.response_synthesizer import ResponseSynthesizer
from core.memory.registry import MemoryRegistry
from core.memory.sqlite_memory import SQLiteMemory
from core.orchestrator import Orchestrator
from core.specialized_agents import ResearchAgent, SpecializedAgentRegistry
from core.specialized_agents.llm_delegation_planner import LLMDelegationPlanner
from pathlib import Path


def create_model_gateway(config=None):
    """Construct the configured model provider behind the shared gateway."""
    from core.config import get_config
    config = config or get_config()
    provider_name = config.model_provider

    if provider_name not in {"mistral", "qwen", "qwen3", "llama_cpp", "ollama", "fake"}:
        raise ValueError(
            f"Unsupported MODEL_PROVIDER: {provider_name}"
        )
    try:
        if provider_name == "mistral":
            from models.providers.mistral import MistralProvider

            provider = MistralProvider(
                model_name=config.mistral_model,
                api_key=config.mistral_api_key,
            )

        elif provider_name == "qwen":
            from models.providers.qwen import QwenProvider

            provider = QwenProvider(
                model_name=config.qwen_model,
                adapter_path=config.qwen_adapter_path,
            )

        elif provider_name == "qwen3":
            from models.providers.qwen3 import Qwen3Provider

            provider = Qwen3Provider(
                model_path=config.qwen3_model_path,
                fallback_model_path=config.qwen3_fallback_model_path,
                max_input_tokens=config.qwen3_max_input_tokens,
                max_new_tokens=config.qwen3_max_new_tokens,
            )

        elif provider_name == "llama_cpp":
            from models.providers.llama_cpp import LlamaCppProvider

            provider = LlamaCppProvider(
                model_path=config.llama_cpp_model_path,
                n_ctx=config.llama_cpp_n_ctx,
                n_threads=config.llama_cpp_n_threads,
                max_new_tokens=config.llama_cpp_max_new_tokens,
            )

        elif provider_name == "ollama":
            from models.providers.ollama import OllamaProvider

            provider = OllamaProvider(
                model_name=config.ollama_model,
                host=config.ollama_host,
            )

        else:
            from models.providers.fake import FakeProvider

            provider = FakeProvider(model_name=config.fake_model)
    except Exception as exc:
        raise ModelProviderError(
            provider_name,
            type(exc).__name__,
        ) from exc

    return ModelGateway(provider=provider)


def create_support_policy_service(config=None):
    """Compose the isolated Support policy capability without loading its models."""
    from apps.support.policy.service import SupportPolicyService
    from apps.support.policy.store import SupportPolicyStore
    from core.config import get_config
    from rag.embedder import Embedder

    config = config or get_config()

    def model_gateway_factory():
        if config.model_provider == "fake":
            raise RuntimeError(
                "A non-test model provider is required for policy answers."
            )
        return create_model_gateway(config)

    return SupportPolicyService(
        SupportPolicyStore(config.support_policy_db_path),
        embedder=Embedder(
            model_name=config.rag_embedding_model_id,
            model_path=config.rag_embedding_model_path,
        ),
        model_gateway_factory=model_gateway_factory,
        top_k=config.support_policy_top_k,
        relevance_threshold=config.support_policy_relevance_threshold,
        chunk_size=config.support_policy_chunk_size,
        chunk_overlap=config.support_policy_chunk_overlap,
    )


def create_support_operations_service(config=None):
    """Compose durable Support cases and controlled referral workflows."""
    from apps.support.operations.service import SupportOperationsService
    from apps.support.operations.store import SupportOperationsStore
    from core.config import get_config

    config = config or get_config()
    return SupportOperationsService(
        SupportOperationsStore(config.support_operations_db_path),
        referral_categories=config.support_fraud_referral_categories,
        escalation_recipients=config.support_escalation_recipients,
    )


def create_agent(rag_documents_path=None, *, enable_rag=True):

    # -------------------------
    # Model
    # -------------------------

    from core.config import get_config
    config = get_config()
    model_gateway = create_model_gateway(config)

    # -------------------------
    # RAG
    # -------------------------

    if not enable_rag:
        rag = None
    elif rag_documents_path is None:
        rag = RAGPipeline(
            enable_inference=config.local_rag_inference_enabled,
            embedding_model_id=config.rag_embedding_model_id,
            embedding_model_path=config.rag_embedding_model_path,
        )
    else:
        rag = RAGPipeline(
            enable_inference=config.local_rag_inference_enabled,
            documents_path=rag_documents_path,
            embedding_model_id=config.rag_embedding_model_id,
            embedding_model_path=config.rag_embedding_model_path,
        )

    knowledge_sources = KnowledgeSourceRegistry()

    if rag is not None:
        knowledge_sources.register(RAGKnowledgeSource(rag))
    if config.sql_database_path:
        knowledge_sources.register(
            SQLKnowledgeSource(
                SQLiteBackend(config.sql_database_path),
                aliases=("sqlite database",),
            )
        )

    # -------------------------
    # Tools
    # -------------------------

    tool_registry = ToolRegistry()

    tool_registry.register(
        CalculatorTool()
    )

    tool_registry.register(
        StringFormatterTool()
    )

    tool_registry.register(
        TextAnalyzerTool()
    )

    # -------------------------
    # Execution
    # -------------------------

    policy = DefaultPolicy()

    workflows = WorkflowRegistry()
    workflows.register(KnowledgeGroundedAnswerWorkflow())

    # execution_manager is created later after optional components (e.g., knowledge graph) are configured
    # so that optional registries can be injected into it at construction time.

    # -------------------------
    # Planner
    # -------------------------

    planner = Planner(
        model_gateway=model_gateway,
        tool_registry=tool_registry,
        knowledge_source_registry=knowledge_sources,
        workflow_registry=workflows,
    )

    # -------------------------
    # Agent
    # -------------------------

    observer = Observer()

    decision_maker = DecisionMaker()

    context_manager = ContextManager()

    response_synthesizer = ResponseSynthesizer(
        model_gateway=model_gateway
    )

    # Optional persistent memory: configure via PERSISTENT_MEMORY_DB environment variable.
    memory_registry = None
    # Persistent memory DB path from centralized config
    persistent_db = config.persistent_memory_db
    if persistent_db:
        memory_registry = MemoryRegistry()
        db_path = Path(persistent_db)
        # Ensure parent dirs exist
        if not db_path.parent.exists():
            try:
                db_path.parent.mkdir(parents=True, exist_ok=True)
            except Exception:
                pass
        memory_registry.register(SQLiteMemory(str(db_path)))

    # Optional knowledge graph: controlled by centralized config (backward compatible)
    knowledge_graph_registry = None
    if config.knowledge_graph_enabled or config.neo4j_uri:
        knowledge_graph_registry = KnowledgeGraphRegistry()
        if config.knowledge_graph_enabled:
            knowledge_graph_registry.register(InMemoryKnowledgeGraph())
        if config.neo4j_uri:
            knowledge_graph_registry.register(
                Neo4jKnowledgeGraph(
                    uri=config.neo4j_uri,
                    username=config.neo4j_username or "",
                    password=config.neo4j_password or "",
                    database=config.neo4j_database,
                    name=config.neo4j_graph_name,
                )
            )
    planner.knowledge_graph_registry = knowledge_graph_registry

    # Create the ExecutionManager after optional components have been configured
    execution_manager = ExecutionManager(
        retrieval=rag,
        tool_registry=tool_registry,
        model_gateway=model_gateway,
        knowledge_source_registry=knowledge_sources,
        knowledge_graph_registry=knowledge_graph_registry,
        policy=policy,
        workflow_registry=workflows,
    )
    resource_router = ResourceRouter(
        knowledge_source_registry=knowledge_sources,
        knowledge_graph_registry=knowledge_graph_registry,
    )

    # Read max parallel tasks from config; default 1 keeps legacy sequential behavior
    try:
        max_parallel = int(config.max_parallel_tasks)
    except Exception:
        max_parallel = 1

    agent = Agent(
        execution_manager=execution_manager,
        planner=planner,
        observer=observer,
        decision_maker=decision_maker,
        context_manager=context_manager,
        response_synthesizer=response_synthesizer,
        policy=policy,
        workflow_registry=workflows,
        memory_registry=memory_registry,
        knowledge_graph_registry=knowledge_graph_registry,
        max_parallel_tasks=max_parallel,
        resource_router=resource_router,
    )

    # Optional orchestrator: wire an LLM-based delegation planner when autonomous delegation is enabled
    orchestrator = None
    enable_autonomous = config.autonomous_delegation_enabled
    if enable_autonomous:
        try:
            max_delegs = int(config.max_autonomous_delegations)
        except Exception:
            max_delegs = 4
        specialized_registry = SpecializedAgentRegistry()
        # register the default ResearchAgent for discovery (preserve earlier behavior)
        try:
            specialized_registry.register(ResearchAgent(agent))
        except ValueError:
            pass
        # Build an LLM-backed delegation planner that will propose plans in JSON
        delegation_planner = LLMDelegationPlanner(model_gateway=model_gateway, base_planner=DelegationPlanner(specialized_registry), specialized_agent_registry=specialized_registry, max_delegations=max_delegs)
        orchestrator = Orchestrator(agent=agent, workflow_registry=workflows, specialized_agent_registry=specialized_registry, delegation_planner=delegation_planner)
    else:
        orchestrator = Orchestrator(agent=agent, workflow_registry=workflows)

    return agent


def create_orchestrator(
    agent=None,
    workflow_registry=None,
    specialized_agent_registry=None,
):
    """Optional composition helper for the thin orchestrator boundary.

    Existing callers can still use create_agent() directly without any specialized
    agent configuration. If a registry is not supplied, the orchestrator remains
    backward compatible and continues to route only regular Agent and workflow
    requests.
    """
    if agent is None:
        agent = create_agent()

    registry = specialized_agent_registry
    if registry is None:
        registry = SpecializedAgentRegistry()
        try:
            registry.register(ResearchAgent(agent))
        except ValueError:
            pass

    return Orchestrator(
        agent=agent,
        workflow_registry=workflow_registry,
        specialized_agent_registry=registry,
    )
