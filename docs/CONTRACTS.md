# Vexux-AI Contracts Reference

This document provides the authoritative documentation for all data structures and protocol interfaces defined in `core/contracts/`.

All inter-module communication in Vexux-AI is governed by these contracts.

## API Contracts

`POST /api/v1/agent/run` and `POST /api/v1/orchestrator/run` accept `query`,
optional `session_id`/`user_id`, and the existing routing fields (`agent`,
`workflow`, and `delegations`). Responses contain `success`, redacted `output`
and `error`, request/session identity, optional `orchestration_id`, and safe
metadata. Validation failures are handled by FastAPI; execution failures retain
the existing controlled `AgentResponse` semantics.

`POST /api/v1/fraud/investigate` uses the registered fraud workflow's
deterministic intent plan. Explicit investigations retain the investigation
report contract; targeted transaction, alert, account, connection, device-count,
timeline, alert-linked transaction, correlated-analysis, and comparison
requests run through the same workflow and Agent response synthesis path.
Complex correlated analysis uses a bounded `InvestigationPlan`; source failures
remain visible as partial structured results. The endpoint returns the
synthesized `output` and preserves authoritative structured workflow data under
`metadata.structured_result`.
`metadata.request_status` distinguishes request-level partial completion from
an individual investigation's status. Customer routing accepts only the
supported `C####` customer identifier convention; other entity identifiers are
reported as unsupported and are not treated as customers.

### Frontend failure presentation

The fraud investigation response may include the structured `failure` contract:
`category`, `request_id`, safe `message`, and `retryable`. The frontend maps
categories to neutral guidance (`unsupported_query`, `clarification_required`),
actionable information (`missing_customer`), a warning (`authorization`), or
an error (provider, infrastructure, generation, and internal failures).
Partial outcomes use an amber informational presentation and retain available
investigation evidence.

Structured failure text is shown only when it exactly matches a known safe
message for that category; otherwise the frontend uses its category fallback.
Raw `error` strings, exception details, and stack traces are not used as
user-facing fallback text. Unknown categories receive a generic safe error.
Investigation RAG references are rendered only when
`metadata.rag_references_safe` is explicitly `true`.

The frontend treats network failures separately from HTTP responses. HTTP 401
and 403 responses are presented as authorization failures; other 4xx responses
receive a safe request-correction message, and 5xx responses receive a safe
service-error message. A well-formed structured backend failure is retained
when present, but its message is still checked against the frontend safe-message
list. Malformed JSON or an unexpected successful response shape is reported as
an unexpected service response. Arbitrary HTTP response bodies are never
displayed.

Protected API routes require trusted ASGI authentication middleware to populate
`scope["user"]` and `scope["auth"]`. The explicit local demo middleware supplies
this identity only when `VEXUX_AUTH_MODE=demo` is enabled in a local
environment; it is not a production identity provider. Missing identity
returns 401, and missing role, customer, dashboard, or audit scopes return 403.
The body `user_id` is accepted for request compatibility but never selects the
security actor. Investigator routes require the investigator actor and
`fraud:investigator`; a Support principal cannot satisfy that dependency.
Support chat uses `POST /api/v1/support/chat` and requires the Support actor and
`fraud:support`. The Support policy catalog is isolated from Investigator RAG:
only explicitly uploaded Markdown/plain-text documents can enter it, each
upload/replacement is pending by default, and only approved/indexed content is
retrieved for answers. Chat responses use the `grounded` or `no_evidence`
status and include structured citations; when no approved evidence is
available, the service returns a safe no-evidence response without generating
an answer. The catalog does not retrieve customer, transaction, account,
alert, risk, investigation, or graph data. No approved Support policy corpus
or synthetic policy-manager identity is currently configured.

Support policy routes are:

| Route | Authorization | Purpose |
|---|---|---|
| `GET /api/v1/support/policies` | Support + `fraud:support` | List approved document metadata; policy managers may include pending metadata |
| `GET /api/v1/support/policies/search` | Support + `fraud:support` | Search approved/indexed policy evidence only |
| `GET /api/v1/support/policies/{document_id}` | Support + `fraud:support` | Read approved document content; managers may inspect pending documents |
| `POST /api/v1/support/policies` | Support + `support:policy:manage` | Upload `.md`/`.txt`; starts pending |
| `PUT /api/v1/support/policies/{document_id}` | Support + `support:policy:manage` | Replace content; revokes approval and requires reapproval |
| `POST /api/v1/support/policies/{document_id}/approve` | Support + `support:policy:manage` | Approve and index a document |
| `POST /api/v1/support/policies/{document_id}/reindex` | Support + `support:policy:manage` | Rebuild the approved Support index |
| `DELETE /api/v1/support/policies/{document_id}` | Support + `support:policy:manage` | Remove a document and rebuild the index |

`support:policy:manage` is not granted to the synthetic Support or Admin
identities. External identity configuration must explicitly grant it to an
authorized Support manager before lifecycle controls are available.

`GET /api/v1/support/overview` is a Support-only dashboard endpoint. It requires
`fraud:support` and `support:conversation:read`, and returns only a count and
recent title/timestamp metadata from the authenticated subject's own
conversations, plus case, pending-escalation, active-referral counts, and
recent activity scoped to cases created by or assigned to that subject. It
reports explicit unavailable/not-configured states for customer lookup, policy
documents, and policy retrieval. It does not resolve the fraud database,
investigator agent, or graph services. Customer lookup is not implemented
pending approval of its data source, field allowlist, masking, and
customer-level entitlements.

Support operations use a dedicated SQLite store configured by
`SUPPORT_OPERATIONS_DB_PATH` (default
`data/support_operations/support_operations.sqlite3`). The versioned schema
stores Support cases, internal notes, activity, assignment history,
escalations, and explicit fraud referrals. Case reads are restricted to cases
the authenticated Support subject created or is assigned. Case request models
reject extra fields, including customer references; no existing fraud
customer, transaction, account, alert, risk, investigation, or graph service is
used by these routes.

| Route | Authorization | Purpose |
|---|---|---|
| `GET /api/v1/support/cases` | Support + `fraud:support` | List owned/assigned cases; filter by status, priority, assignee, escalation/referral status, or search text |
| `POST /api/v1/support/cases` | Support + `fraud:support` | Create and assign a case to its authenticated creator |
| `GET/PATCH /api/v1/support/cases/{case_id}` | Support + `fraud:support` | Read or update an owned/assigned case |
| `POST /api/v1/support/cases/{case_id}/assignment` | Support + `fraud:support`; target-specific scope to assign another identity | Assign a case; creator and current assignee access remain subject-scoped |
| `POST /api/v1/support/cases/{case_id}/notes` | Support + `fraud:support` | Add an internal note visible only to authorized Support case participants |
| `POST /api/v1/support/cases/{case_id}/escalations` | Support + `fraud:support` | Escalate only to configured recipient identities |
| `GET /api/v1/support/escalation-recipients` | Support + `fraud:support` | List configured escalation recipient identifiers |
| `POST /api/v1/support/escalations/{id}/acknowledge` or `/resolve` | Configured recipient or matching `support:escalation:manage:<recipient>` | Change escalation state |
| `POST /api/v1/support/cases/{case_id}/referrals` | Support + `fraud:support` | Submit an explicit, allowlisted referral using a configured category |
| `GET /api/v1/investigator/referrals` and `GET /{referral_id}` | Investigator + `fraud:investigator` | Read submitted referral fields and referral history only |
| `POST /api/v1/investigator/referrals/{id}/{action}` | Investigator + `fraud:investigator` | Review, accept, reject, request information, or complete a referral |
| `POST /api/v1/support/referrals/{id}/responses` | Support + `fraud:support` and case ownership | Respond to an Investigator information request |

`SUPPORT_FRAUD_REFERRAL_CATEGORIES` and
`SUPPORT_ESCALATION_RECIPIENTS` default to empty. Referral submission and
escalation creation remain unavailable until approved values are configured.
Assigning a case to another employee requires
`support:case:assign:<normalized-identity>`; assigning an accepted referral to
another Investigator requires `fraud:referral:assign:<normalized-identity>`.
No synthetic identity is granted these target-specific scopes. A referral
contains only its explicitly submitted reason, configured category, and
contextual summary; Support notes are never projected into Investigator
responses, and creating a referral never creates an investigation.

Conversation authorization is split by role. Support uses
`support:conversation:read` and `support:conversation:write`; investigators use
`fraud:conversation:read` and `fraud:conversation:write`. Both roles preserve
the authenticated-subject ownership digest and per-owner database filtering.
Conversation scopes do not grant customer-data access.

| Surface | Principal and scope | Current behavior |
|---|---|---|
| Support overview | Support + `support:conversation:read` | Own-conversation metadata, owned/assigned case counts and activity, and explicit blocked/unavailable feature states |
| Support chat | Support + `fraud:support` | Grounded answer with citations or safe no-evidence response using approved Support documents only |
| Support policy reads/search | Support + `fraud:support` | Approved catalog content only; pending documents are hidden from ordinary Support |
| Support policy management | Support + `support:policy:manage` | Upload/replacement starts pending; approval/reindex/delete audited; scope not assigned to synthetic identities |
| Support conversations | Support + `support:conversation:read/write` | Subject-owned conversation history |
| Support case operations | Support + `fraud:support` plus ownership filters | Owned/assigned cases, internal notes, configured escalations, explicit referrals |
| Investigator referral inbox | Investigator + `fraud:investigator` | Explicit referral payload and lifecycle only; no Support notes |
| Shared system status | Authenticated subject + `fraud:status:read` | Support currently has this scope; business confirmation is pending |
| Support customer lookup | None | Not implemented; approval decisions remain blocking |
| Investigator customer reads | Investigator + per-customer scope or `fraud:customer:*` | Existing protected investigator capability |

Customer reads require an investigator principal and either a scope such as
`fraud:customer:C1001` for every requested customer or the privileged
`fraud:customer:*` scope. The Orchestrator API requires global customer scope.
Dashboard and trace access additionally require investigator role plus
`fraud:dashboard:read` and `fraud:audit:read`, respectively.

The API emits request start/completion audit events and the trace endpoint
filters by request or orchestration ID. Authenticated Support denials (HTTP
403), demo-session origin/CSRF failures, and conversation-owner misses (HTTP
404) emit `authorization_denied` events containing only the role, route
template, method, and generic reason; request bodies, customer IDs, and
conversation IDs are not recorded. It never returns prompts, credentials,
stack traces, or unredacted secret-bearing payloads. `/health` performs no
dependency calls; `/ready` validates provider configuration only.

---

## Knowledge graph contract

`KnowledgeGraphContract` defines generic node, relationship, and neighbor
operations. `KnowledgeGraphRegistry` is the sole registration boundary. The
repository includes `InMemoryKnowledgeGraph` and an optional
`Neo4jKnowledgeGraph` adapter; Neo4j records are normalized into the contract's
plain dictionaries before reaching execution, evidence, or audit layers.
Neo4j identifiers are passed as query parameters, and arbitrary Cypher is not
part of the contract.

Multiple graph instances may use different contract implementations in one
request. Authorization is evaluated for every named graph before execution;
results retain each graph name as evidence provenance for cross-graph
aggregation.

## SQL knowledge source

`SQLKnowledgeSource` implements `KnowledgeSourceContract` for structured
relational reads. `SQLiteBackend` supplies real SQLite execution through the
existing `KnowledgeSourceRegistry`; the source validates one read-only
`SELECT`, passes optional DB-API parameters to the backend, and normalizes
rows to `structured_data` evidence. Vendor-specific SQL drivers require their
own backend adapter and configuration.

A multi-source investigation may combine graph requests with a registered SQL
source through the existing execution manager. Each source is authorized
before its protected read, and evidence retains `customer_graph`,
`fraud_graph`, or `business_db` provenance.

## Fraud investigation workflow contracts

`apps/fraud/workflow.py` defines the application-level
`InvestigationPlan` and `InvestigationStep` contracts. Steps carry dependencies,
resource names, structured inputs, bounded retries, status, and an
`EvidenceSet`. Plans validate duplicate IDs, unknown dependencies, cycles, and
maximum step counts before execution. `FraudInvestigationPlanner` creates the
deterministic initial plan; `FraudInvestigationWorkflow` executes each step
through the existing `ExecutionManager`, resource registries, and policy.
Suspicious relationships may add one bounded continuation step, while the
Phase 3 `FraudInvestigationService` remains the source of deterministic
correlation facts.

`plan_query()` also routes bounded targeted reads: SQL-backed transactions,
alerts, accounts, alert/transaction joins, and chronological transaction/alert
events; graph-backed connections; and a deterministic distinct device count.
Explicit pattern/correlation requests use a bounded complex plan over requested
SQLite and graph operations. Source failures are reported without discarding
successful source results. It recognizes customer comparisons and sends
policy-only or mixed operational/reference requests through the existing Agent
plan and retrieval path. Targeted results carry a synthesis requirement so the
`ResponseSynthesizer` can explain only recorded rows, relationships, and
deterministic calculations. Graph routing requires an explicit entity ID and
does not fall back to a default customer.

## Security and authorization

`SecurityContext` is a frozen identity contract whose claims and attributes
are copied into read-only mappings. `Agent.run()` rejects a conflicting legacy
actor when a trusted context supplies an actor ID. `AuthorizationRequest`
validates actor, resource, and action shape. The default policy rejects unknown
resource types/actions, while application policies add domain-specific rules.
Audit storage redacts sensitive metadata and credential-bearing strings before
retaining events.

---

## 1. Execution Contracts (`core/contracts/execution.py`)

### 1.1 `Task`
A dataclass representing an individual, executable action within a plan.

```python
@dataclass
class Task:
    id: str
    description: str
    input: Dict[str, Any] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)
    # Optional dependency list: other task IDs that must complete successfully
    # before this task becomes ready. Backward compatible: omit or empty means
    # no dependencies.
    depends_on: list[str] = field(default_factory=list)

```

- **Fields (added behavior):**
  - `depends_on` (`list[str]`): Optional list of task IDs this task depends on. When present, the Planner and Agent will validate that the referenced IDs exist, that no self-dependencies or cycles are present, and that execution follows dependency semantics (ready tasks only execute when all predecessors succeeded). Default: `[]`.
```

- **Fields**:
  - `id` (`str`): Unique identifier for the task (e.g. `"task-1"`).
  - `description` (`str`): Human-readable description of what the task accomplishes.
  - `input` (`Dict[str, Any]`): Input parameters and arguments required for execution (e.g., `{"query": "..."}` or `{"tool": "calculator", "arguments": {...}}`). Default: `{}`.
  - `metadata` (`Dict[str, Any]`): Metadata specifying routing and execution constraints (e.g. `{"capability": "retrieval" | "tool" | "model"}`). Default: `{}`.
- **Producer**: `Planner` (`create_plan`, `replan`).
- **Consumer**: `ExecutionManager` (`execute`, `_execute_*`), `AgentContext` (`current_task`).
- **Purpose**: Encapsulates a discrete unit of work to be dispatched to a capability.

---

### 1.2 `Plan`
A dataclass holding an ordered sequence of tasks to fulfill a request.

```python
@dataclass
class Plan:
    tasks: list[Task] = field(default_factory=list)
```

- **Fields**:
  - `tasks` (`list[Task]`): List of `Task` instances in the intended order of execution. Default: `[]`.
- **Producer**: `Planner` (`create_plan`, `replan`).
- **Consumer**: `Agent` (`run`), `ContextManager` (`set_plan`).
- **Purpose**: Represents the full execution plan devised by the planner.


> Configuration note: Bounded local concurrency is exposed via the environment variable `AGENT_MAX_PARALLEL_TASKS` (integer). By default this is `1` to preserve legacy sequential behavior. When set to a value >1 the Agent may execute independent ready tasks concurrently (bounded ThreadPoolExecutor). This configuration does not change the Task/Plan contracts themselves; it only affects the Agent's scheduling behavior.

---

### 1.3 `AgentContext`
A dataclass containing the full execution context and state for an agent request.

```python
@dataclass
class AgentContext:
    request_id: str
    session_id: Optional[str] = None
    user_id: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=datetime.utcnow)
    current_plan: Optional[Plan] = None
    current_task: Optional[Task] = None
    observations: list[Observation] = field(default_factory=list)
    completed_tasks: list[Task] = field(default_factory=list)
    conversation_history: list[Dict[str, Any]] = field(default_factory=list)
```

- **Fields**:
  - `request_id` (`str`): Unique identifier for the current execution run (typically a UUID).
  - `session_id` (`Optional[str]`): Optional session identifier for multi-turn conversations. Default: `None`.
  - `user_id` (`Optional[str]`): Optional user identifier. Default: `None`.
  - `metadata` (`Dict[str, Any]`): Arbitrary runtime context metadata. Default: `{}`.
  - `created_at` (`datetime`): UTC timestamp when the context was initialized. Default: `datetime.utcnow`.
  - `current_plan` (`Optional[Plan]`): The active `Plan` currently being executed. Default: `None`.
  - `current_task` (`Optional[Task]`): The `Task` currently being processed. Default: `None`.
  - `observations` (`list[Observation]`): Chronological history of observations produced during this execution run. Default: `[]`.
  - `completed_tasks` (`list[Task]`): Chronological list of `Task` objects that completed execution with successful observations. Default: `[]`.
  - `conversation_history` (`list[Dict[str, Any]]`): Bounded prior session turns copied into this request context. Default: `[]`.
- **Producer**: `ContextManager` (`create`, `set_plan`, `set_task`, `add_observation`, `add_completed_task`).
- **Consumer**: `Agent` (`run`), `ExecutionManager` (`execute`).
- **Purpose**: Holds runtime state, active pointers, and execution traces for a single agent invocation.

`SecurityContext` (`core/contracts/identity.py`) is an optional application-
supplied identity contract with `actor_id`, `roles`, `claims`, `attributes`,
and `authentication_method`. It carries authenticated identity information
without coupling core contracts to a particular identity provider or domain
role. `Agent.run(security_context=...)` uses its `actor_id` when no legacy
`user_id` is supplied.

---

### 1.4 `ExecutionResult`
A dataclass capturing the raw outcome returned by capability execution.

```python
@dataclass
class ExecutionResult:
    success: bool
    output: Any = None
    error: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
```

- **Fields**:
  - `success` (`bool`): `True` if execution completed without error, `False` otherwise.
  - `output` (`Any`): The raw output payload produced by the capability (e.g. calculation result, answer string, or query results). Default: `None`.
  - `error` (`Optional[str]`): Error message if execution failed. Default: `None`.
  - `metadata` (`Dict[str, Any]`): Optional execution metadata. Default: `{}`.
- **Producer**: `ExecutionManager` (`execute`, `_execute_retrieval`, `_execute_tool`, `_execute_model`).
- **Consumer**: `Observer` (`observe`).
- **Purpose**: Bridges low-level execution outcomes back to the agent layer before observation normalization.

---

### 1.5 `Intent`
A dataclass representing the classified user intent and extracted parameters.

```python
@dataclass
class Intent:
    name: str
    confidence: float = 0.0
    entities: Dict[str, Any] = field(default_factory=dict)
```

- **Fields**:
  - `name` (`str`): The classification category name (`"retrieval"`, `"tool"`, or `"general"`).
  - `confidence` (`float`): Model confidence score between 0.0 and 1.0. Default: `0.0`.
  - `entities` (`Dict[str, Any]`): Extracted parameters (e.g., `{"topic": "EC2"}` or `{"tool": "calculator", "math_expression": "24 * 7"}`). Default: `{}`.
- **Producer**: `Planner` (`understand_intent`, `_parse_intent`) for compatibility and focused intent tests.
- **Consumer**: Intent-specific callers and tests; the active Agent path uses structured `create_plan()` directly.
- **Purpose**: Retained intent representation; it is not the active multi-task planning contract.

---

### 1.6 Specialized Agent Contract (`core/contracts/orchestrator.py`)
A thin protocol for role-specific adapters that can be selected by the orchestrator.

```python
class SpecializedAgentContract(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def description(self) -> str: ...

    def run(self, request: Any, session_id: str | None = None, user_id: str | None = None) -> AgentResponse:
        ...
```

- **Fields**:
  - `name` (`str`): Stable identifier used for deterministic explicit selection, e.g. `"research"`.
  - `description` (`str`): Short capability description for discovery and metadata.
- **Producer**: Any specialized adapter implementing a role-specific entrypoint.
- **Consumer**: `Orchestrator` when an explicit `agent` key is present in the request.
- **Purpose**: Keeps role-specific execution opt-in and domain-agnostic without duplicating the base `Agent` control loop.

> Explicit deterministic specialization is currently the only supported model. Automatic agent selection and multi-agent coordination remain future work.

### Integration contract usage

Phase 29 integration tests exercise these existing contracts together rather than
introducing new execution contracts. Multi-graph retrieval carries explicit graph
names and identifiers into `ExecutionManager`, authorization decisions remain
resource-level, and results retain `EvidenceSet` provenance. Delegation uses the
existing `DelegationPlan` and `DelegationResult` contracts. Audit records and
responses must contain safe metadata only; prompts, credentials, and raw
secret-bearing outputs are not part of these application contracts.

---

### 1.7 Authorization Contracts (`core/contracts/authorization.py`)
A minimal resource-level authorization contract used by the policy layer to decide whether an actor may perform an action on a named resource.

```python
@dataclass
class AuthorizationRequest:
    actor: Optional[str]
    resource_type: str
    resource_name: Optional[str]
    action: str
    context: Optional[dict] = None

@dataclass
class AuthorizationDecision:
    allowed: bool
    reason: Optional[str] = None
    policy_name: str = "authorization"
```

- **Purpose**: Encapsulate a simple allow/deny decision for resource types such as `knowledge_graph`, `knowledge_source`, `specialized_agent`, and `workflow`.
- **Producer**: Policy implementations (e.g., `DefaultPolicy.authorize_resource`).
- **Consumer**: Enforcement points in `ExecutionManager` and `Orchestrator` which call into the policy to make deterministic allow/deny decisions before using protected resources.

Notes:
- The contract is intentionally small and resource-oriented — it is not a full RBAC/IAM model and deliberately omits external identity provider integration.
- Decisions must be surfaced as controlled failures (error + safe metadata) and must not leak raw protected outputs.

### 1.8 DelegationPlan Contract

The controlled multi-agent planning layer uses a domain-agnostic, explicit delegation plan that reuses the existing `Task` dependency semantics without introducing a second graph abstraction.

```python
@dataclass
class DelegationRequest:
    target_agent: str
    request: Any
    metadata: Dict[str, Any] = field(default_factory=dict)
    delegation_id: Optional[str] = None
    depends_on: list[str] = field(default_factory=list)
    input: Any = None

@dataclass
class DelegationPlan:
    delegations: list[DelegationRequest] = field(default_factory=list)
```

- **Fields**:
  - `target_agent` (`str`): registered agent name to invoke.
  - `request` (`Any`): request payload or query for that agent.
  - `delegation_id` (`Optional[str]`): stable identifier for the work unit.
  - `depends_on` (`list[str]`): IDs of upstream delegated work that must complete before this delegation becomes eligible.
  - `input` (`Any`): optional structured input payload or dataflow-bound object.
- **Producer**: `DelegationPlanner` in the specialized-agent planning layer.
- **Consumer**: `Orchestrator` to validate, order, and execute the explicit plan.
- **Purpose**: small, structured, deterministic delegation scheduling without autonomous agent spawning or multi-agent memory.

### Orchestration metadata
The orchestrator enriches every delegation run with minimal, privacy-conscious observability metadata. When a request contains `delegations` the returned `AgentResponse` will include an `orchestration_id` in `response.metadata` and each `DelegationResult.metadata` will include:
- `orchestration_id`: stable id for this fan-out run
- `delegation_id`: the delegation's id
- `selected_agent`: the agent name used
- `dependency_status`: one of `executed` or `blocked`

This metadata is intentionally small and safe for logging and trace correlation. Sensitive raw outputs remain subject to existing policy and redaction rules.

### 1.8 Delegation Request / Result Contracts
The orchestrator still returns per-delegation results in a minimal, deterministic structure.

```python
@dataclass
class DelegationResult:
    target_agent: str
    success: bool
    output: Any = None
    error: Optional[str] = None
    delegation_id: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
```

- **Producer**: `Orchestrator` when a request includes an explicit `delegations` list or a single `agent` selection.
- **Consumer**: callers that need a structured result for each delegated execution without introducing a separate agent messaging protocol.
- **Purpose**: preserves the target agent, per-delegation identity, success/failure state, and safe metadata while keeping all execution inside the existing `Agent` and `SpecializedAgent` contracts.

---

## 2. Observation Contract (`core/contracts/observation.py`)

### 2.1 `Observation`
A dataclass capturing the evaluated semantic outcome of a task execution.

```python
@dataclass
class Observation:
    success: bool
    output: Any = None
    error: Optional[str] = None
    summary: Optional[str] = None
    task_id: Optional[str] = None
```

- **Fields**:
  - `success` (`bool`): Boolean flag indicating whether the execution achieved its intended goal.
  - `output` (`Any`): Evaluated output payload forwarded from `ExecutionResult`. Default: `None`.
  - `error` (`Optional[str]`): Error details forwarded from `ExecutionResult`. Default: `None`.
  - `summary` (`Optional[str]`): Human-readable textual summary of what occurred during execution. Default: `None`.
  - `task_id` (`Optional[str]`): Unique identifier of the `Task` that generated this observation. Default: `None`.
- **Producer**: `Observer` (`observe`).
- **Consumer**: `DecisionMaker` (`decide`), `Agent` (`run`), `ContextManager` (`add_observation`), `Planner` (`replan`, `understand_intent`).
- **Purpose**: Provides a standardized observation contract that drives decision making and replanning.

---

## 3. Response Contract (`core/contracts/response.py`)

### 3.1 `AgentResponse`
A dataclass representing the final output delivered by the agent to the caller.

```python
@dataclass
class AgentResponse:
    success: bool
    output: Any = None
    error: Optional[str] = None
    trace: Optional[list] = None
  metadata: Dict[str, Any] = field(default_factory=dict)
```

- **Fields**:
  - `success` (`bool`): Overall success status of the agent run.
  - `output` (`Any`): Final output payload returned to the user/client. Default: `None`.
  - `error` (`Optional[str]`): Top-level failure description if the request could not be satisfied. Default: `None`.
  - `trace` (`Optional[list]`): Chronological list of `Observation` objects capturing every step taken during the run. Default: `None`.
  - `metadata` (`Dict[str, Any]`): Request/session/user identifiers and other response metadata. Default: `{}`.
- **Producer**: `Agent` (`run`).
- **Consumer**: External caller, API client, or test scripts (`test_agent.py`).
- **Purpose**: Unified response packet providing result data and full execution auditability.

---

## 4. Capability Protocols (`core/contracts/capabilities.py`)

### 4.1 `Capability` (Protocol)
Generic structural interface for any pluggable capability.

```python
class Capability(Protocol):
    @property
    def name(self) -> str: ...
    def execute(self, input_data: Dict[str, Any]) -> Any: ...
```
- **Members**:
  - `name -> str`: Name of the capability.
  - `execute(input_data: Dict[str, Any]) -> Any`: Executes the capability with input dictionary.
- **Purpose**: Generic contract for modular capability extensions.

---

### 4.2 `RetrievalContract` (Protocol)
Structural interface for retrieval and knowledge components.

```python
class RetrievalContract(Protocol):
    def retrieve(self, query: str, k: int = 3) -> List[Dict[str, Any]]: ...
```
- **Members**:
  - `retrieve(query: str, k: int = 3) -> List[Dict[str, Any]]`: Searches for top-`k` relevant chunks given a text query.
- **Purpose**: Standard contract for semantic and lexical retrievers.

---

### 4.3 `KnowledgeSourceContract` (Protocol)
Domain-agnostic interface for registered knowledge providers.

```python
class KnowledgeSourceContract(Protocol):
    @property
    def name(self) -> str: ...
    @property
    def description(self) -> str: ...
    @property
    def capabilities(self) -> List[str]: ...
    def retrieve(query: str, k: int | None = None) -> List[Dict[str, Any]]: ...
```
- **Members**:
  - `name -> str`: Stable source identifier.
  - `description -> str`: Human-readable source summary.
  - `capabilities -> List[str]`: Operations offered by the source.
  - `retrieve(query, k)`: Retrieves source-specific knowledge for the existing retrieval capability; successful registry retrievals retain the existing structured result fields and add the selected `source` name.
- **Implemented By**: `RAGKnowledgeSource` (`rag/knowledge_source.py`).
- **Managed By**: `KnowledgeSourceRegistry` (`core/knowledge/registry.py`).
- **Purpose**: Allows future knowledge implementations to be registered without changing the Agent control loop.

---

### 4.4 `ToolContract` (Protocol)
Structural interface for agent-invocable tools.

```python
class ToolContract(Protocol):
    @property
    def name(self) -> str: ...
    @property
    def description(self) -> str: ...
    @property
    def input_schema(self) -> Dict[str, Any]: ...
    def execute(self, arguments: Dict[str, Any]) -> Any: ...
```
- **Members**:
  - `name -> str`: Identifier of the tool (e.g. `"calculator"`).
  - `description -> str`: Textual description of what the tool does.
  - `input_schema -> Dict[str, Any]`: Lightweight object schema describing accepted arguments.
  - `execute(arguments: Dict[str, Any]) -> Any`: Performs tool computation using provided arguments dict.
- **Implemented By**: `CalculatorTool` (`core/tools/calculator.py`).
- **Managed By**: `ToolRegistry` (`core/tools/registry.py`).
- **Purpose**: Interface ensuring plug-and-play tool integration.

---

### 4.5 `MemoryContract` (Protocol)
Structural interface for memory stores.

```python
class MemoryContract(Protocol):
    def store(self, key: str, value: Any) -> None: ...
    def retrieve(self, key: str) -> Any: ...
```
- **Members**:
  - `store(key: str, value: Any) -> None`: Persists a key-value pair.
  - `retrieve(key: str) -> Any`: Retrieves the value associated with a key.
- **Purpose**: Interface for future session, episodic, or long-term memory systems (currently planned).

---

### 4.5 `ModelProviderContract` (Protocol)
Structural interface for language model backends.

```python
class ModelProviderContract(Protocol):
    @property
    def name(self) -> str: ...
    def generate(self, prompt: str, **kwargs) -> str: ...
```
- **Members**:
  - `name -> str`: Identifier of the model provider (e.g. `"qwen"`).
  - `generate(prompt: str, **kwargs) -> str`: Generates text completion for the provided prompt.
- **Implemented By**: `QwenProvider` (`models/providers/qwen.py`).
- **Used By**: `ModelGateway` (`core/model_gateway/gateway.py`).
- **Purpose**: Decouples model inference details (tokenization, chat templates, quantization, sampling) from the rest of the application.

---

## MemoryContract (core/contracts/capabilities.py)

The `MemoryContract` documents the minimal interface for persistent memory backends used in Phase 9.

```python
class MemoryContract(Protocol):
    @property
    def name(self) -> str: ...

    def store(self, scope: str, content: str, memory_id: Optional[str] = None) -> str: ...

    def retrieve(self, scope: str, query: Optional[str] = None, limit: int = 10) -> List[Dict[str, Any]]: ...

    def clear(self, scope: str) -> None: ...
```

- **Behavioral guarantees**:
  - `store` MUST return a stable `memory_id` for the persisted record.
  - Implementations SHOULD reject obvious secret-like values and MAY apply repository redaction utilities.
  - `retrieve` MUST only return records for the provided `scope` — scopes are isolated by design.
  - `clear` MUST remove all records belonging to the given `scope`.

- **Purpose**: Keep the contract domain-agnostic and small so different storage backends (SQLite, cloud DB) can be plugged in safely.

---

## KnowledgeRequest (core/contracts/knowledge.py)

A small, domain-agnostic dataclass used by the KnowledgeDecision component to express which knowledge capability should be used to satisfy a query.

```python
from dataclasses import dataclass, field
from typing import Optional, Dict, Any

@dataclass
class KnowledgeRequest:
    kind: str  # one of "rag", "knowledge_source", "graph"
    query: str
    source: Optional[str] = None
    operation: Optional[str] = None
    params: Dict[str, Any] = field(default_factory=dict)
    graph_requests: list[Dict[str, Any]] = field(default_factory=list)
```

- **Purpose**: Normalize and validate the intent to use a particular knowledge capability without executing retrievals. The contract is intentionally small and domain-agnostic so it can be used across the Planner, Decision, and Execution components. When a single high-level request needs multiple independent graph lookups, callers may populate `graph_requests` with explicit `graph_name`, `operation`, and `parameters` entries; the execution layer executes those requests in parallel and returns raw results with evidence. Applications may inject their own schema-aware result processor without adding domain rules to core.
