# Vexux-AI Architecture

## 1. Overview & System Philosophy

Vexux-AI is a modular, use-case-independent AI agent framework built around Small Language Models (SLMs), Retrieval-Augmented Generation (RAG), tool execution, and an iterative plan-execute-observe-decide control loop.

The core architecture is organized to keep the agent control flow completely decoupled from underlying model weights, specific prompt structures, vector stores, and external tool implementations.

---

## Production runtime boundaries

Provider selection and authentication are application/runtime concerns. The
generic composition root selects the configured `MODEL_PROVIDER`; Mistral and
Qwen providers are loaded lazily, so selecting `fake` does not import or
initialize unused heavyweight provider stacks. RAG embedding/model files are
loaded lazily from the configured local-only path; normal startup does not
download weights. Grounded RAG answer generation uses the configured
`ModelGateway`, independently of the optional legacy
`ENABLE_LOCAL_RAG_INFERENCE` path.

Applications may supply a generic `SecurityContext` containing an actor ID,
roles, claims, and attributes through `Agent.run()`. The authentication
mechanism remains outside Vexux core. The HTTP API now requires trusted ASGI
authentication middleware to populate `scope["user"]` and `scope["auth"]`;
request-body `user_id` is not an authority. Customer reads require trusted
customer scopes, while dashboard and audit-trace routes require their own
privileged scopes. Conversation history is never an authorization input.
The HTTP conversation API persists user-owned histories in the existing
`OBSERVABILITY_DB_PATH` SQLite file. Ownership is derived from the trusted
authenticated subject, hashed before storage, and enforced in every query;
browser `localStorage` is not used as an ownership boundary.

The fraud investigation runner is an application composition that injects
resources, identities, and policy into this platform boundary; those concepts
are not required by the core agent. Domain-specific fraud fixtures and policies
live under `apps/fraud/`, while the generic runtime remains in `core/`.

The real local fraud composition in `apps/fraud/real.py` registers
`customer_graph` and `fraud_graph` through `KnowledgeGraphRegistry`, and
`business_db` through `KnowledgeSourceRegistry`. The fraud app owns resource
names, aliases, policy, schemas, seed data, and environment configuration;
core owns contracts, routing, authorization enforcement, execution, evidence,
and audit.

Security contexts are immutable identity inputs at the execution boundary.
Authorization decisions are made by policy before adapter calls, and audit
events are centrally redacted before storage. Fraud-specific restrictions
remain in `apps/fraud/`; the generic policy only rejects malformed or unknown
resource/action requests.

Observability consists of live structured logging and in-memory execution
state, audit events, trace data, and a local SQLite store containing sanitized
records plus derived runtime metrics. This is local persistent observability,
not a distributed OpenTelemetry, ELK, or Grafana platform.
The path is configured with `OBSERVABILITY_DB_PATH` and defaults to
`data/observability/vexux_observability.db`; writes are best-effort and cannot
interrupt agent execution.

Conversation follow-ups are interpreted only when the current request explicitly
references available session history. The interpreter supplies generic prior
turn context to planning; standalone requests remain isolated. Agent progress is
published as generic `ProgressEvent` callbacks, independent of terminal
rendering, and includes measured phase durations where available.
Structured outputs may provide an optional follow-up formatter that receives a
generic follow-up kind and the previous response, keeping deterministic
continuation presentation with the result-owning application.

Neo4j owns relationship-oriented entities and traversal. SQLite owns the real
fraud application's operational records such as transactions, alerts,
investigations, and event metadata. The shared MySQL backend remains available
for other consumers; SQLite and in-memory graphs also support deterministic
tests and lightweight demos.

```text
Fraud Dataset Generator -> SQLiteFraudRepository -> fraud SQLite database
                         -> Neo4jFraudStore -> Neo4j

SQLKnowledgeSource -> SQLiteBackend -> SQLite
                   -> MySQLBackend -> mysql-connector-python -> MySQL

Agent -> ResourceRouter -> authorization -> ExecutionManager
      -> registries -> adapters -> database -> evidence/audit
```

The fraud application adds a bounded workflow on top of this same path:

```text
FraudInvestigationPlanner -> InvestigationPlan/Steps -> ExecutionManager
        -> ResourceRouter -> authorization -> registries/adapters
        -> Observer -> deterministic FraudInvestigationService -> InvestigationResult
```

The workflow owns conditional fraud-specific continuation and bounded
replanning under `apps/fraud/`; it does not alter the generic Agent scheduler or
move factual correlation into a model.

## Support operational workflows

Support operations are an application capability isolated under
`apps/support/operations/`, composed through `core/composition.py` and
accessed through role-specific API dependencies. Its versioned SQLite database
(`SUPPORT_OPERATIONS_DB_PATH`) is separate from the fraud and conversation
stores. Transactional records include Support cases, participant assignments,
internal notes, activity, escalation state, explicit fraud referrals, referral
history, and durable operation audit events.

Case access is restricted in the database query to the authenticated creator
or current assignee. Investigator referral routes require the Investigator
principal and expose only explicitly submitted referral fields and referral
history; they never join or return Support notes. Support does not receive
Investigator customer, transaction, account, balance, risk, alert, graph, or
investigation services through this workflow. Creating a referral does not
create an investigation; an Investigator must explicitly review and accept it.

Referral categories and escalation-recipient identities are configuration
inputs (`SUPPORT_FRAUD_REFERRAL_CATEGORIES` and
`SUPPORT_ESCALATION_RECIPIENTS`) and default to empty. The application does not
invent team/supervisor mappings or synthetic identities for those values.
Cross-identity case or referral assignment requires a matching explicit
target-specific scope. The Support dashboard reads only owner/assignee-scoped
case counts and activity plus its existing Support conversation and policy
metadata. Customer-profile access remains blocked pending approval of an
authoritative source, permitted fields, masking, and customer entitlements.

The fraud API asks that workflow for an intent plan before execution. Explicit
investigations remain on the deterministic investigation path; targeted SQL
and graph questions execute bounded, parameterized operations through the same
workflow and are synthesized by the configured ModelGateway. Device counts
are calculated from distinct connected `Device` nodes before synthesis.
Policy-only requests use RAG, while mixed operational/reference questions use
the workflow and RAG as separate tasks. Supported customer IDs are restricted
to the dataset's `C####` convention, and graph retrieval never substitutes a
default customer when the request lacks an explicit identifier. Request status
and individual investigation status remain separate when identifiers are
unsupported or evidence is partial.

The generic multi-graph executor returns registered graph results and evidence.
Application-specific result correlation and presentation are injected by the
application composition; core does not infer domain schemas or entity meanings.
The fraud API exposes relational evidence under `sqlite`; its former `mysql`
response field remains as a compatibility alias for existing clients.

## 2. The Three Conceptual Layers

```text
┌─────────────────────────────────────────────────────────────────┐
│                      INNER / AGENT LAYER                        │
│                                                                 │
│   ┌─────────────┐        ┌─────────────┐       ┌────────────┐   │
│   │   Planner   │ ───►   │  Execution  │ ───►  │  Observer  │   │
│   └─────────────┘        └─────────────┘       └────────────┘   │
│          ▲                                            │         │
│          │                 ┌───────────────┐          │         │
│          └──────────────── │ DecisionMaker │ ◄────────┘         │
│               (Replan)     └───────────────┘                    │
└─────────────────────────────────┬───────────────────────────────┘
                                  │
┌─────────────────────────────────▼───────────────────────────────┐
│                    MIDDLE / ARCHITECTURE LAYER                  │
│                                                                 │
│  - Model Gateway (core/model_gateway/gateway.py)                │
│  - Tool Registry (core/tools/registry.py)                       │
│  - Execution Manager (agent/execution_manager.py)               │
│  - Context Manager (core/context/context_manager.py)            │
│  - Contracts & Protocols (core/contracts/)                      │
│  - Dependency Injection Composition Root (core/composition.py)  │
└─────────────────────────────────┬───────────────────────────────┘
                                  │
┌─────────────────────────────────▼───────────────────────────────┐
│                     DATA / CAPABILITY LAYER                     │
│                                                                 │
│  - RAG Pipeline (DocumentLoader, Chunker, Embedder, FAISS, ...) │
│  - Model Providers (Ollama, Mistral, and optional Qwen adapter) │
│  - Training & Fine-Tuning (SFTTrainer, LoRAManager, Datasets)   │
│  - Concrete Tools (CalculatorTool)                              │
└─────────────────────────────────────────────────────────────────┘
```

### Layer 1: Inner / Agent Layer
Contains the cognitive and control-loop primitives. This layer is responsible for planning, executing tasks against context, evaluating outcomes, recovering from failures, and synthesizing final answers.
- **Agent** (`agent/agent.py`): Coordinates the lifecycle loop across multiple tasks and manages replanning. As of Phase 13 the Agent also supports dependency-aware scheduling for Plan tasks (see "DAG / Dependency-aware execution" below).
  - **Planner** (`agent/planner.py`): Generates and validates structured plans. Planner now accepts an optional `depends_on` field on each Task and validates dependency correctness (duplicate IDs, unknown deps, self-deps, cycles). Planner continues to generate recovery plans that preserve task IDs for replanning.
- **Observer** (`agent/observer.py`): Normalizes raw execution outcomes into structured observations linked with `task_id`.
- **DecisionMaker** (`agent/decision.py`): Determines whether an observation satisfies the goal (`DONE`) or requires a new plan (`REPLAN`).
- **ResponseSynthesizer** (`agent/response_synthesizer.py`): Synthesizes multi-task observation outputs into a clear, unified final response.
- **Specialized Agents** (`core/specialized_agents/`): Optional role adapters around the existing Agent. The current reference implementation is `ResearchAgent`, a narrow adapter that reuses the agent's normal execution pipeline instead of creating a second planner or scheduler.
- **Controlled Delegation** (`core/orchestrator.py`): An explicit, deterministic way to fan out a request to multiple named agents; each delegated execution remains isolated to its own request-scoped context and results are aggregated without introducing automatic routing or a second scheduler.
- **Delegation Planning** (`core/specialized_agents/planner.py`): A small, controlled planning component that normalizes a structured `delegations` list into a `DelegationPlan`, validates IDs, dependencies, and dataflow references, and preserves DAG semantics without executing the underlying agents.

### Layer 2: Middle / Architecture Layer
Provides structural boundaries, data contracts, and dependency mediation.
- **Contracts** (`core/contracts/`): Strict dataclasses and `typing.Protocol` interfaces defining execution payloads, observations, capabilities, and agent responses.
- **ContextManager** (`core/context/context_manager.py`): Maintains state, tracks historical execution traces, records completed tasks, and isolates session/request metadata.
- **Progress events** (`core/contracts/progress.py`): Publishes typed, domain-neutral lifecycle events through an optional callback for terminal, API, and other consumers.
- **ModelGateway** (`core/model_gateway/gateway.py`): Mediates LLM/SLM generation behind a standardized interface (`ModelProviderContract`).
- **ToolRegistry** (`core/tools/registry.py`): In-memory registry for discovering and executing tools implementing `ToolContract`.
- **ExecutionManager** (`agent/execution_manager.py`): Dispatches execution tasks to RAG, tools, or direct model calls. It also supports explicit multi-graph retrieval tasks by executing multiple graph requests in parallel and aggregating the results with preserved graph provenance.
- **Orchestrator** (`core/orchestrator.py`): Selects the execution owner; it delegates to the direct Agent, workflows, or an explicitly selected specialized agent without redesigning the underlying execution stack.
- **Specialized Agent Registry** (`core/specialized_agents/`): Optional discovery/lookup registry for role-specific adapters. The current reference implementation is a thin `ResearchAgent` wrapper around the existing Agent.
- **Composition Root** (`core/composition.py`): Factory module (`create_agent()`) that wires concrete instances and handles dependency injection; optional orchestrator helpers can register specialized agents without changing the default Agent path.
- **Knowledge Graph Registry** (`core/knowledge/graph_registry.py`): Tracks independently registered graph implementations through `KnowledgeGraphContract`. The in-memory backend and optional `Neo4jKnowledgeGraph` adapter can coexist; each external backend requires an adapter and the core remains vendor-agnostic.
- **Heterogeneous multi-graph execution**: A single multi-graph request can route registered graph resources to different backends using the existing `ExecutionManager`, bounded execution, evidence, authorization, and audit boundaries. Domain-specific correlation is supplied by the application.
- **FastAPI API** (`api/main.py`): Thin HTTP boundary delegating requests to the composition-root Agent.
- **SQL knowledge source** (`core/knowledge/sql_source.py`): Contract-level adapter to relational data. `SQLiteBackend` is an optional real backend selected through `SQL_DATABASE_PATH`; the core remains vendor-agnostic and accepts only read-only single statements.
- **Multi-source investigation**: Existing graph and knowledge-source registries can be used together for independent retrievals. Results retain source-specific evidence; an application may correlate them using its own domain schema.
- **Evaluation Suite** (`evaluation/`): Deterministic system-level evaluation runner with 44 scenarios.

### Authorization Boundary (Phase 24)

A small, resource-aware authorization boundary has been added to the architecture to control access to sensitive resources (knowledge graphs, registered knowledge sources, workflows, and specialized agents) while preserving the existing policy boundary and security/redaction mechanisms.

Key behaviors (implemented):

- Authorization contract types: `AuthorizationRequest` and `AuthorizationDecision` exist under `core/contracts/authorization.py` and express actor identity, resource type/name, action, and resulting decision metadata.
- Policy extension: `DefaultPolicy` exposes `authorize_resource(actor, resource_type, resource_name, action, context)` which returns a `PolicyDecision`. The default implementation is permissive to preserve backward compatibility.
- Enforcement points: the `ExecutionManager` and `Orchestrator` call `authorize_resource` prior to using protected resources:
 - ExecutionManager authorizes single-graph access, multi-graph access (before parallel submission), and registered knowledge-source access.
 - Orchestrator authorizes specialized-agent delegation before executing a delegated request.
- Multi-graph authorization occurs before any graph execution/submission; if any required graph is denied the current implementation rejects the entire multi-graph request and does not execute any of the requested graphs.
- Authorization failures are returned as controlled failures (clear error strings and safe metadata) and do not cause uncaught exceptions, nor do they silently fall back to alternative resources.
- Observability: authorization decisions are surfaced via execution/response metadata (policy name and safe reason) without exposing internal policy implementation details or raw protected data.
- Security separation: authorization is distinct from the existing security/redaction mechanisms — the authorization layer decides access; redaction remains responsible for removing or masking sensitive payloads in traces.

This keeps the authorization layer small, deterministic, and domain-agnostic while integrating with the established policy boundary and preserving existing behavior when no custom policy is configured.

Authorization questions follow the same separation: `ResourceRouter` creates
`AuthorizationRequest` values for explicitly named resources, the injected
policy returns decisions, and `ResponseSynthesizer` presents only safe resource
names and outcomes. Conversation history is never treated as authorization.

The synthetic customer/fraud/SQLite composition is kept in
`scripts/manual/demo_fixtures.py`. The generic composition root and core
components do not require those fixtures; the manual runner supplies them as
replaceable registered resources and a demo-only policy.

### Production API boundary (Phase 30)

The FastAPI layer exposes the existing Agent at `POST /api/v1/agent/run` and the
thin Orchestrator at `POST /api/v1/orchestrator/run`. Both use the same safe
request/response shape and preserve `AgentResponse` success and error semantics.
The API accepts caller-supplied `session_id`, but derives its actor and claims
from a trusted ASGI-authenticated principal. Protected routes fail with 401
when no trusted principal is present and 403 when required scopes are missing.
The explicit local demo mode populates that ASGI identity from an expiring
server-side session; it does not add a production identity provider. Legacy
request-body `user_id` is ignored for authorization.

Investigator-only API routes require both the investigator actor and
`fraud:investigator`; Support principals cannot satisfy this dependency.
`POST /api/v1/support/chat` has an explicit Support dependency requiring
`fraud:support` and performs no model or data-source access while the
authoritative policy corpus remains unapproved. Customer reads require an
investigator principal plus `fraud:customer:C####` for each requested customer,
or the deliberately privileged `fraud:customer:*` scope. The Orchestrator API
requires global customer scope because its delegated execution boundary does
not yet propagate customer-scoped claims. Dashboard aggregates and
orchestration traces additionally require `fraud:dashboard:read` and
`fraud:audit:read`, respectively, and the investigator role.

`GET /api/v1/support/overview` requires Support plus
`support:conversation:read`. Its metrics and recent activity are calculated
only from the authenticated subject's existing conversation records. It does
not initialize or query fraud-data repositories. Customer lookup remains
blocked until the authoritative profile source, field allowlist/masking rules,
and per-customer entitlements are approved.

Support policy retrieval is a separate application capability under
`apps/support/policy/`, with its own SQLite document catalog and vector index.
It accepts explicitly uploaded Markdown/plain-text documents only; it does not
scan or import the Investigator RAG folders, fraud policies, or customer data.
Uploads and replacements start pending, and only explicitly approved documents
are indexed and searchable. `support:policy:manage` is required for upload,
replacement, approval, reindex, and deletion; no synthetic identity receives
that scope. Support chat retrieves only approved indexed evidence, returns
structured citations, and responds with a no-evidence result when no evidence
meets the configured relevance threshold. The repository does not contain an
approved Support policy corpus, so a local empty library cannot produce
policy-grounded answers until an authorized manager configures one.

Conversation reads and writes use distinct role scopes:
`support:conversation:read/write` for Support and
`fraud:conversation:read/write` for investigators. The authenticated-subject
owner digest and database per-owner filters remain shared and unchanged.

Authenticated Support HTTP 403 responses, demo-session origin/CSRF failures,
and conversation-owner 404 responses are recorded as `authorization_denied`
audit events without request bodies or resource identifiers. The audit event
is defense-in-depth; authorization dependencies remain the access boundary.
Support's current `fraud:status:read` scope and shared system-status route are
unchanged pending business confirmation.

`GET /health` is a process liveness check. `GET /ready` validates the centralized
configuration without making model or network calls. `/api/v1/status` and
`GET /api/v1/orchestrator/{id}/trace` require an authenticated principal; the
trace route also checks the audit scope and returns only matching redacted
events.

### End-to-end integration scenarios (Phase 29)

The integration coverage exercises the existing secured multi-graph flow:
`Orchestrator -> authorization -> multi-graph retrieval -> aggregation -> EvidenceSet -> response -> audit`.
Required multi-graph requests are all-or-nothing: a denied graph prevents submission of every graph request.

The autonomous delegation scenario uses `LLMDelegationPlanner` with an injected deterministic
gateway, validates the structured plan through `DelegationPlanner`, and records delegated-agent
audit events. Invalid model JSON is a controlled planning failure with no fallback execution.

Configuration portability is verified through `MODEL_PROVIDER=fake` and the existing centralized
configuration boundary. Persistent memory remains optional and is only used when explicitly
configured; it is not written implicitly for ordinary requests. Integration tests use synthetic
data and do not add a scheduler, graph backend, security framework, or distributed infrastructure.

### Layer 3: Data / Capability Layer
Houses the domain-specific models, data processors, vector indices, training loops, and concrete tools.
- **RAG Subsystem** (`rag/`): File-based document loader, sliding-window chunker, `SentenceTransformer` embedder (`BAAI/bge-small-en-v1.5`), FAISS flat IP vector index, and contextual prompt builder.
- **Model Subsystem** (`models/`, `training/`): Hugging Face causal LM loader with 4-bit BitsAndBytes quantization, fine-tuned LoRA adapters (Qwen 2.5 0.5B Instruct), and standalone inference scripts.
- **Tools Subsystem** (`core/tools/`): Standalone capabilities such as the mathematical expression evaluator (`CalculatorTool`).
- **Training Subsystem** (`training/`, `lora/`, `data/`, `experiments/`): SFTTrainer fine-tuning factory, dataset loaders, JSONL formatters, and QLoRA training scripts.

---

## 3. Implementation Status: Implemented vs. Planned

| Component | Status | Location / Details |
| :--- | :--- | :--- |
| **Agent Loop (Multi-Task & Recovery)** | **IMPLEMENTED** | `agent/agent.py` — supports sequential multi-task execution, scoped failure recovery, retry loop (up to 2 retries), and trace preservation. |
| **Structured Planning & Recovery** | **IMPLEMENTED** | `agent/planner.py` — generates validated sequential `Plan`/`Task` JSON and targeted recovery plans. |
| **Observer & Decision Maker** | **IMPLEMENTED** | `agent/observer.py`, `agent/decision.py` — maps `ExecutionResult` to `Observation` (with `task_id`) and decides `DONE`/`REPLAN`. |
| **Response Synthesizer** | **IMPLEMENTED** | `agent/response_synthesizer.py` — synthesizes multi-task observation outputs into unified final answers. |
| **Context Management & Sessions** | **IMPLEMENTED** | `core/context/context_manager.py` — manages request traces and bounded in-memory conversation history by `session_id`. |
| **Model Gateway** | **IMPLEMENTED** | `core/model_gateway/gateway.py` — wraps `ModelProviderContract`. |
| **Tool Registry & Calculator Tool** | **IMPLEMENTED** | `core/tools/registry.py`, `core/tools/calculator.py` — registered tool execution. |
| **Local RAG Pipeline** | **IMPLEMENTED** | `rag/` — scored retrieval through `RAGPipeline.retrieve()` with configurable top-k and relevance handling. |
| **Knowledge Source Abstraction** | **IMPLEMENTED** | `KnowledgeSourceRegistry` dispatches the current RAG source through `RAGKnowledgeSource`; retrieval tasks may select registered sources and grounded responses attribute the selected source. |
| **Qwen 2.5 SLM Provider (LoRA)** | **IMPLEMENTED** | `models/providers/qwen.py` — loads `Qwen/Qwen2.5-0.5B-Instruct` with PEFT adapter from `models/checkpoints`. |
| **QLoRA Fine-Tuning Pipeline** | **IMPLEMENTED** | `training/train.py`, `training/factory.py`, `experiments/qlora_train.py`. |
| **Contracts (`execution`, `observation`, `response`, `capabilities`)** | **IMPLEMENTED** | `core/contracts/` — dataclasses and protocols. |
| **Multi-Agent Execution** | **PLANNED** | Not implemented. The current system is strictly single-agent. |
| **Dynamic Multi-Step Graph / DAG Planning** | **IMPLEMENTED (Phase 13, 14)** | `agent/planner.py` & `agent/agent.py` — Planner accepts optional `depends_on` on Tasks; Agent executes dependency-aware scheduling. Phase 13 introduced deterministic sequential DAG execution and failure propagation. Phase 14 adds bounded local concurrency: independent ready tasks may execute in parallel (configurable via `AGENT_MAX_PARALLEL_TASKS`, default 1). Limitations: execution remains local-only (no distributed scheduling), no dataflow/output-substitution, and cycles are rejected. |
| **Dynamic Tool Discovery** | **IMPLEMENTED** | `ToolRegistry` metadata, including lightweight input schemas, is injected into Planner prompts. |
| **Persistent Memory (`MemoryContract`)** | **PLANNED** | Protocol defined in `core/contracts/capabilities.py`, but no concrete store exists. |
| **Evaluation Suite (`evaluation/`)** | **IMPLEMENTED** | 44 deterministic system-level scenarios with category and failure reporting. |
| **Streaming / Asynchronous Execution** | **PLANNED** | All current execution and generation calls are synchronous. |

---

## 4. Current Execution Flow

When a client invokes `agent.run(query)`:

```mermaid
sequenceDiagram
    autonumber
    actor Client
    participant Agent as Agent (agent.py)
    participant ContextMgr as ContextManager
    participant Planner as Planner (planner.py)
    participant ModelGW as ModelGateway
    participant ExecMgr as ExecutionManager
    participant Capability as Capability (RAG / Tool / Model)
    participant Observer as Observer (observer.py)
    participant Decision as DecisionMaker (decision.py)
    participant Synthesizer as ResponseSynthesizer

    Client->>Agent: run(query)
    Agent->>ContextMgr: create(request_id, session_id, user_id)
    ContextMgr-->>Agent: AgentContext

    loop Up to max_retries (default: 2)
        alt First Attempt (retry_count == 0)
                Agent->>Planner: create_plan(query, conversation_context)
                Planner->>ModelGW: generate(structured plan prompt)
                ModelGW-->>Planner: validated JSON plan
                Planner-->>Agent: Plan (List of Tasks)
        else Subsequent Retries (replan)
            Agent->>Planner: replan(query, last_observation, failed_task)
            Planner->>ModelGW: generate(prompt)
            ModelGW-->>Planner: JSON recovery response
            Planner-->>Agent: Recovery Plan (Scoped to failed task)
        end

        Agent->>ContextMgr: set_plan(context, plan)

        loop For each Task in Plan.tasks
            Agent->>ContextMgr: set_task(context, task)
            Agent->>ExecMgr: execute(task, context)

            alt capability == "retrieval"
                ExecMgr->>Capability: KnowledgeSourceRegistry.get(source).retrieve(query, top_k)
            else capability == "tool"
                ExecMgr->>Capability: ToolRegistry.execute(tool_name, arguments)
            else capability == "model"
                ExecMgr->>Capability: ModelGateway.generate(prompt)
            end
              Capability-->>ExecMgr: structured retrieval/tool/model output
            ExecMgr-->>Agent: ExecutionResult(success, output, error)

            Agent->>Observer: observe(execution_result, task)
            Observer-->>Agent: Observation(success, output, error, summary, task_id)
            Agent->>ContextMgr: add_observation(context, observation)

            Agent->>Decision: decide(observation)
            Decision-->>Agent: DecisionType (DONE or REPLAN)

            alt Decision == DONE
                Agent->>ContextMgr: add_completed_task(context, task)
                Note over Agent: Continue loop to next task
            else Decision == REPLAN
                Note over Agent: Break task loop & increment retry_count
            end
        end

        opt All Tasks in Plan completed successfully
            Agent->>Synthesizer: synthesize(query, context.observations)
            Synthesizer-->>Agent: final_output
            Agent-->>Client: AgentResponse(success=True, output=final_output, trace)
        end
    end

    alt Exhausted retries without completion
        Agent-->>Client: AgentResponse(success=False, error="Agent could not complete the request.", trace)
    end
```

---

## 5. Component Breakdown

### 5.1 Agent (`agent/agent.py`)
- **Class**: `Agent`
- **Responsibilities**:
  - Initializes request context via `ContextManager`.
  - Executes the outer retry loop (bounded by `max_retries = 2`).
  - Dispatches ready tasks from the active `Plan` sequentially by default;
    configured parallel execution may run independent ready tasks concurrently.
  - Invokes `Observer` and `DecisionMaker` after every task.
  - On task success, records the task into `context.completed_tasks`.
  - On task failure, triggers `Planner.replan()` with the failed task and preserves remaining unexecuted tasks without repeating completed tasks.
  - Delegates final response generation to `ResponseSynthesizer` upon successful completion.

### 5.2 Planner (`agent/planner.py`)
- **Class**: `Planner`
- **Responsibilities**:
  - `create_plan(query, conversation_context)`: Prompts the SLM for a structured JSON plan and validates every task before creating `Plan` and `Task` objects.
  - `replan(query, observation, failed_task, conversation_context)`: Generates and validates a single recovery task scoped specifically to `failed_task`.
  - Tool metadata and input schemas are obtained dynamically from `ToolRegistry`; registered knowledge-source metadata is included without embedding individual source implementations.

### 5.3 Execution Manager (`agent/execution_manager.py`)
- **Class**: `ExecutionManager`
- **Responsibilities**:
  - Inspects `task.metadata["capability"]`.
  - Routes `retrieval` through `KnowledgeSourceRegistry` when configured and returns the existing structured query/results/context output.
  - Routes `tool` to `ToolRegistry.execute()`.
  - Routes `model` to `ModelGateway.generate()`.
  - Wraps results and exceptions into an `ExecutionResult`.

### 5.4 Observer (`agent/observer.py`)
- **Class**: `Observer`
- **Responsibilities**:
  - Evaluates `ExecutionResult.success`.
  - Produces an `Observation` dataclass instance with `task_id` and descriptive summary annotations.

### 5.5 Decision Maker (`agent/decision.py`)
- **Class**: `DecisionMaker`
- **Responsibilities**:
  - Evaluates an `Observation` to return `DecisionType.DONE` (if `observation.success` is `True`) or `DecisionType.REPLAN` (if `False`).

### 5.6 Response Synthesizer (`agent/response_synthesizer.py`)
- **Class**: `ResponseSynthesizer`
- **Responsibilities**:
  - Collects outputs from all successful observations in the request trace.
  - Uses deterministic formatters when a result provides one and invokes
    `ModelGateway.generate()` when synthesis across outputs is needed; it does
    not replace authoritative structured results with generated output.

### 5.7 Context Manager (`core/context/context_manager.py`)
- **Class**: `ContextManager`
- **Responsibilities**:
  - Instantiates and updates `AgentContext`.
  - Manages `observations`, `current_plan`, `current_task`, and `completed_tasks`.
  - Maintains bounded in-memory conversation history isolated by `session_id`.

### 5.8 Model Gateway & Providers (`core/model_gateway/`, `models/providers/`)
- **`ModelGateway`**: Dispatches generation prompts to any implementation of `ModelProviderContract`.
- The composition root selects the configured `fake`, `ollama`, `mistral`, or
  `qwen` provider; provider selection does not silently fall back.
- **`QwenProvider`**: Implements `ModelProviderContract` using Hugging Face's `AutoTokenizer` and `AutoModelForCausalLM` combined with a PEFT LoRA adapter loaded from `models/checkpoints`. Supports greedy decoding (`do_sample=False`) and sampling (`temperature`, `top_p`, `top_k`).

### 5.12 API and Observability
- **FastAPI** (`api/main.py`): Exposes `POST /api/v1/agent/run`, validates requests, delegates to `Agent.run()`, and serializes `AgentResponse`.
- **Observability**: Publishes generic progress callbacks, structured logs,
  audit events, and traces; sanitized records and derived metrics are also
  persisted in the local SQLite observability store.
- The API does not contain planning, execution, observation, or retry orchestration logic.

### 5.9 Tool Registry & Concrete Tools (`core/tools/`)
- **`ToolRegistry`**: In-memory registry with `register()`, `get()`, `list_tools()`, `describe_tools()`, and `execute()` methods.
- **`CalculatorTool`**: Implements `ToolContract`, executing arithmetic expressions using a restricted `eval` namespace (`__builtins__: {}`).

### 5.10 RAG Pipeline (`rag/`)
- **`DocumentLoader`**: Loads text and Markdown policy/reference documents in
  deterministic path order, retaining source and section metadata.
- **`TextChunker`**: Splits document sections into overlapping chunks while
  preserving document, section, source, and chunk-index metadata.
- **`Embedder`**: Lazily initializes CPU `SentenceTransformer` from the
  configured local-only `BAAI/bge-small-en-v1.5` model directory; validates
  embedding shape and normalizes vectors. ModelScope is used only by the
  explicit single-file download utility.
- **`VectorStore`**: Manages a normalized FAISS `IndexFlatIP` index and
  validates vector dimensions, counts, and finite values.
- **`Retriever`**: Encodes non-empty queries and searches `VectorStore`;
  `RAGPipeline` applies the configured similarity threshold.
- **`PromptBuilder`**: Marks retrieved policy content as untrusted reference
  data and supplies source metadata to the generation model.
- **`RAGPipeline`**: Provides distinct retrieval and answer-generation paths.
  Answer generation uses the configured `ModelGateway`; retrieval errors and
  generation errors remain distinguishable.
- **`RAGKnowledgeSource`**: Adapts `RAGPipeline.retrieve()` to the generic `KnowledgeSourceContract` without changing RAG behavior.

### 5.11 Knowledge Sources (`core/knowledge/`)
- **`KnowledgeSourceRegistry`**: Registers and describes domain-agnostic sources,
  including RAG and SQL-backed sources; graph resources are registered through
  `KnowledgeGraphRegistry`.
- **Knowledge decision and routing**: `KnowledgeDecision` normalizes supported
  retrieval capabilities. `ResourceRouter` deterministically resolves explicit
  mentions against registered resources before execution; routing remains
  separate from authorization, unknown explicit resources fail, and no LLM
  routing or automatic discovery is performed.

### 5.12 Composition Root (`core/composition.py`)
- **Function**: `create_agent()`
- **Responsibilities**:
  - Wires all subsystems together via dependency injection.
  - Selects the configured model provider, then wires `ModelGateway`,
    `RAGPipeline`, registered knowledge sources and tools, `ExecutionManager`,
    `Planner`, `Observer`, `DecisionMaker`, `ContextManager`,
    `ResponseSynthesizer`, and `Agent`.

### Persistent Memory (Phase 9)
- **Optional**: A minimal persistent-memory layer is available and is disabled by default. Enable by setting the environment variable `PERSISTENT_MEMORY_DB` to a filesystem path.
- **Composition behavior**: When enabled the Composition Root will create a `MemoryRegistry` and register a local `SQLiteMemory` backend pointed at the configured file; the `Agent` receives the `memory_registry` as an optional dependency.
- **Design constraints**:
  - Scoped: memories are stored and queried by an explicit scope identifier (for example a user id or session id).
  - Explicit: persistent memory is only read or written by explicit memory operations; normal agent runs do not automatically persist or retrieve persistent memory.
  - Secure: the memory backend reuses the repository's redaction utilities and rejects obvious secret-like inputs.
  - Minimal: Phase 9 provides store/retrieve/clear only — no embeddings, vector search, or automatic extraction.
