import ast
from contextlib import asynccontextmanager
import hashlib
import json
import logging
import inspect
import re
import sqlite3
from dataclasses import asdict
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any, Literal, Optional
import uuid

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.exception_handlers import http_exception_handler
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from api.security import AuthenticatedPrincipal, get_authenticated_principal
from api.security import (
    get_conversation_read_principal,
    get_conversation_write_principal,
    get_investigator_principal,
    get_status_principal,
    get_support_conversation_read_principal,
    get_support_policy_manager_principal,
    get_support_principal,
)
from api.conversation_store import (
    ConversationConflictError,
    ConversationLimitError,
    ConversationNotFoundError,
    SQLiteConversationStore,
)
from api.authentication import (
    DEMO_ORIGIN_REGEX,
    DemoAuthenticationMiddleware,
    DemoAuthConfigurationError,
    delete_session_cookies,
    initialize_demo_accounts,
    issue_demo_session,
    revoke_demo_session,
    session_public_payload,
    set_session_cookies,
    validate_demo_auth_config,
)
from core.composition import create_agent
from core.composition import create_support_policy_service
from core.composition import create_support_operations_service
from core.orchestrator import Orchestrator
from core.audit_logger import get_events
from core.audit_logger import emit as emit_audit
from core.config import (
    SUPPORTED_MODEL_PROVIDERS,
    load_auth_config_from_env,
    get_config,
    load_config_from_env,
)
from core.contracts.audit import make_event
from core.contracts.response import AgentResponse
from core.security.redaction import redact_sensitive_data
from core.contracts.execution import AgentContext, Plan, Task
from core.contracts.workflow import WorkflowExecutionError
from apps.fraud.real import close_real_agent, create_real_agent
from apps.fraud.data.paths import fraud_database_path
from apps.fraud.data.sqlite_store import SQLiteFraudRepository
from apps.fraud.domain import FraudAggregateInvestigationResult, InvestigationResult
from apps.fraud.identifiers import (
    extract_customer_ids as find_customer_ids,
    extract_unsupported_identifiers,
)
from core.context.follow_up import interpret_follow_up
from apps.fraud.policy import is_support_customer_data_request
from apps.fraud.query_classifier import (
    ConversationContext,
    QueryAction,
    QueryCategory,
    classify_query,
)
from apps.support.policy.service import (
    MAX_DOCUMENT_BYTES,
    MAX_QUERY_LENGTH,
    SupportPolicyGenerationError,
    SupportPolicyIndexError,
    SupportPolicyInputError,
    SupportPolicyService,
)
from apps.support.policy.store import (
    DuplicatePolicyDocumentError,
    PolicyDocumentLimitError,
    PolicyDocumentNotFoundError,
)
from apps.support.operations.service import (
    SupportOperationsInputError,
    SupportOperationsService,
)
from apps.support.operations.store import (
    OperationsConflictError,
    OperationsNotFoundError,
)

logger = logging.getLogger(__name__)


_FAILURE_MESSAGES = {
    "authorization": "You are not authorized to access this information.",
    "configuration": "The investigation service is not fully configured. Contact support.",
    "context_window_exceeded": "The request is too large to process safely. Please narrow the question and try again.",
    "infrastructure": "The investigation could not be completed because a required data source is unavailable.",
    "missing_customer": "A customer ID is required for this investigation request.",
    "internal_error": "The request could not be completed. Please try again.",
    "planning_failed": "The request could not be planned safely. Please try again.",
    "not_found": "The requested customer was not found in the authoritative customer graph.",
    "provider_unavailable": "Response generation is temporarily unavailable. Please try again.",
    "response_generation_failed": "A response could not be generated from the available evidence. Please try again.",
    "retrieval_failed": "Policy references could not be retrieved. Please try again.",
    "workflow_contract": "The investigation workflow returned an invalid result. Please try again.",
}

_SAFE_FAILURE_CATEGORIES = {
    "clarification_required",
    "missing_customer",
    "unsupported_identifier",
    "unsupported_query",
}


def _failure_contract(
    request_id: str,
    category: str,
    message: str,
    retryable: bool,
) -> dict[str, Any]:
    """Return a stable, safe failure payload for API clients."""
    safe_message = _FAILURE_MESSAGES.get(
        category,
        message if category in _SAFE_FAILURE_CATEGORIES else _FAILURE_MESSAGES["internal_error"],
    )
    return {
        "category": category,
        "request_id": request_id,
        "message": safe_message,
        "retryable": retryable,
    }


def _retryable_for_failure(category: str, metadata: dict[str, Any] | None = None) -> bool:
    if metadata is not None and isinstance(metadata.get("retryable"), bool):
        return metadata["retryable"]
    return category in {
        "provider_unavailable",
        "response_generation_failed",
        "timeout",
    }


class AgentRunRequest(BaseModel):
    query: str = Field(min_length=1)
    session_id: Optional[str] = None
    user_id: Optional[str] = None
    agent: Optional[str] = None
    workflow: Optional[str] = None
    delegations: Optional[list[dict[str, Any]]] = None


class SupportChatRequest(BaseModel):
    query: str = Field(min_length=1, max_length=10_000)


class AgentRunResponse(BaseModel):
    request_id: str
    session_id: Optional[str] = None
    user_id: Optional[str] = None
    orchestration_id: Optional[str] = None
    success: bool
    output: Any = None
    error: Optional[str] = None
    trace: list[dict[str, Any]] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class LegacyAgentRunResponse(BaseModel):
    request_id: str
    session_id: Optional[str] = None
    user_id: Optional[str] = None
    success: bool
    output: Any = None
    error: Optional[str] = None
    trace: list[dict[str, Any]] = Field(default_factory=list)


class SupportPolicyCitation(BaseModel):
    document_id: str
    title: str
    version: str
    section: str
    page_number: int | None = None


class SupportChatResponse(BaseModel):
    request_id: str
    success: bool
    output: str
    status: Literal["grounded", "no_evidence"]
    citations: list[SupportPolicyCitation] = Field(default_factory=list)


class SupportPolicyDocumentSummary(BaseModel):
    document_id: str
    filename: str
    title: str
    version: str
    format: Literal["md", "txt"]
    approval_status: Literal["pending", "approved"]
    index_status: Literal["not_indexed", "indexing", "indexed", "failed"]
    created_at: str
    updated_at: str


class SupportPolicyDocumentDetail(SupportPolicyDocumentSummary):
    content: str


class SupportPolicyDocumentList(BaseModel):
    documents: list[SupportPolicyDocumentSummary]
    manager_mode: bool


class SupportPolicySearchResult(BaseModel):
    document_id: str
    title: str
    version: str
    section: str
    page_number: int | None = None
    score: float
    excerpt: str


class SupportPolicySearchResponse(BaseModel):
    results: list[SupportPolicySearchResult]


class SupportPolicyUploadRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    title: str = Field(min_length=1, max_length=200)
    version: str = Field(min_length=1, max_length=64)
    content: str = Field(min_length=1, max_length=MAX_DOCUMENT_BYTES)


class SupportPolicyManagementResponse(BaseModel):
    document: SupportPolicyDocumentSummary


class SupportCaseCreateRequest(BaseModel):
    model_config = {"extra": "forbid"}

    title: str = Field(min_length=1, max_length=160)
    description: str = Field(min_length=1, max_length=4000)
    category: str = Field(min_length=1, max_length=64)
    priority: Literal["low", "normal", "high", "urgent"] = "normal"


class SupportCaseUpdateRequest(BaseModel):
    model_config = {"extra": "forbid"}

    title: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, min_length=1, max_length=4000)
    category: str | None = Field(default=None, min_length=1, max_length=64)
    priority: Literal["low", "normal", "high", "urgent"] | None = None
    status: Literal["open", "in_progress", "pending", "resolved", "closed"] | None = None


class SupportCaseAssignmentRequest(BaseModel):
    model_config = {"extra": "forbid"}

    assignee_id: str = Field(min_length=1, max_length=128)


class SupportCaseNoteRequest(BaseModel):
    model_config = {"extra": "forbid"}

    content: str = Field(min_length=1, max_length=4000)


class SupportCaseEscalationRequest(BaseModel):
    model_config = {"extra": "forbid"}

    reason: str = Field(min_length=1, max_length=1000)
    recipient_id: str = Field(min_length=1, max_length=128)


class SupportReferralCreateRequest(BaseModel):
    model_config = {"extra": "forbid"}

    reason: str = Field(min_length=1, max_length=500)
    category: str = Field(min_length=1, max_length=48)
    contextual_summary: str = Field(min_length=1, max_length=2000)


class SupportReferralResponseRequest(BaseModel):
    model_config = {"extra": "forbid"}

    response: str = Field(min_length=1, max_length=2000)


class InvestigatorReferralActionRequest(BaseModel):
    model_config = {"extra": "forbid"}

    reason: str | None = Field(default=None, max_length=1000)


class InvestigatorReferralAssignmentRequest(BaseModel):
    model_config = {"extra": "forbid"}

    investigator_id: str = Field(min_length=1, max_length=128)


class SupportCaseListResponse(BaseModel):
    cases: list[dict[str, Any]]


class SupportCaseDetailResponse(BaseModel):
    case_id: str
    title: str
    description: str
    category: str
    priority: Literal["low", "normal", "high", "urgent"]
    status: Literal["open", "in_progress", "pending", "resolved", "closed"]
    created_by: str
    assigned_to: str | None
    customer_reference: str | None
    created_at: str
    updated_at: str
    resolved_at: str | None
    notes: list[dict[str, Any]] = Field(default_factory=list)
    activity: list[dict[str, Any]] = Field(default_factory=list)
    assignments: list[dict[str, Any]] = Field(default_factory=list)
    escalations: list[dict[str, Any]] = Field(default_factory=list)
    referrals: list[dict[str, Any]] = Field(default_factory=list)


class SupportReferralCategoriesResponse(BaseModel):
    categories: list[str]


class SupportEscalationRecipientsResponse(BaseModel):
    recipients: list[str]


class SupportReferralListResponse(BaseModel):
    referrals: list[dict[str, Any]]


class SupportReferralCreationResponse(BaseModel):
    referral: dict[str, Any]


class InvestigatorReferralListResponse(BaseModel):
    referrals: list[dict[str, Any]]


class InvestigatorReferralDetailResponse(BaseModel):
    referral_id: str
    case_id: str
    reason: str
    category: str
    contextual_summary: str
    created_by: str
    created_at: str
    status: Literal[
        "submitted", "under_review", "accepted", "rejected",
        "more_information_requested", "completed",
    ]
    assigned_investigator: str | None
    updated_at: str
    history: list[dict[str, Any]]


class SupportOperationsAuditResponse(BaseModel):
    events: list[dict[str, Any]]


class SupportPolicyLibraryOverview(BaseModel):
    approved_policy_count: int
    policy_library_state: Literal[
        "not_configured", "available", "indexing", "degraded"
    ]
    knowledge_retrieval_state: Literal["available", "unavailable"]


class SupportRecentActivity(BaseModel):
    title: str
    updated_at: str


class SupportOverviewResponse(BaseModel):
    conversation_count: int
    case_count: int
    open_case_count: int
    pending_escalation_count: int
    active_referral_count: int
    recent_activity: list[SupportRecentActivity] = Field(default_factory=list)
    customer_lookup_state: Literal["pending_approval"]
    policy_library_state: Literal[
        "not_configured", "available", "indexing", "degraded"
    ]
    knowledge_retrieval_state: Literal["available", "unavailable"]
    approved_policy_count: int


class FraudInvestigationRequest(BaseModel):
    query: str = Field(min_length=1)
    session_id: Optional[str] = None
    customer_id: Optional[str] = None
    user_id: Optional[str] = None


class DemoLoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


class AuthenticatedUserResponse(BaseModel):
    username: str
    display_name: str
    role: str
    security_role: str
    scopes: list[str]
    synthetic_identity: bool
    expires_at: int


class AuthSessionResponse(BaseModel):
    user: AuthenticatedUserResponse
    csrf_token: str


class AuthConfigResponse(BaseModel):
    auth_mode: str
    demo_enabled: bool
    synthetic_identities: list[str]
    demo_shortcuts_enabled: bool


class ConversationMessagePayload(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    role: Literal["user", "assistant"]
    text: Optional[str] = Field(default=None, max_length=100_000)
    response: Optional[dict[str, Any]] = None
    citations: Optional[list[SupportPolicyCitation]] = Field(
        default=None,
        max_length=10,
    )


class ConversationPayload(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=200)
    titleManuallySet: bool = False
    createdAt: str = Field(min_length=1, max_length=64)
    updatedAt: str = Field(min_length=1, max_length=64)
    messages: list[dict[str, Any]] = Field(default_factory=list, max_length=100)


class ConversationRenameRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class APIErrorDetail(BaseModel):
    category: str
    request_id: str
    message: str
    retryable: bool


class FraudInvestigationResponse(BaseModel):
    request_id: str
    session_id: Optional[str] = None
    user_id: Optional[str] = None
    success: bool
    output: Optional[Any] = None
    investigation: Optional[dict[str, Any]] = None
    rag_references: list[dict[str, Any]] = Field(default_factory=list)
    rag_retrieval: Optional[dict[str, Any]] = None
    aggregate_investigation: Optional[dict[str, Any]] = None
    trace: list[dict[str, Any]] = Field(default_factory=list)
    error: Optional[str] = None
    failure: Optional[APIErrorDetail] = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class DashboardSourceStatus(BaseModel):
    state: Literal["available", "degraded", "unavailable", "unknown"]
    detail: str


class DashboardMetrics(BaseModel):
    alerts_total: int | None = None
    alerts_open: int | None = None
    high_severity_open_alerts: int | None = None
    investigations_closed: int | None = None
    investigations_in_progress: int | None = None


class DashboardActivityPoint(BaseModel):
    date: str
    alerts: int
    investigations: int


class DashboardInvestigation(BaseModel):
    investigation_id: str
    customer_id: str
    full_name: str
    case_severity: str
    status: str
    opened_at: str
    closed_at: str | None = None


class DashboardPriorityAlert(BaseModel):
    alert_id: str
    customer_id: str
    full_name: str
    alert_type: str
    severity: str
    created_at: str


class DashboardOverviewResponse(BaseModel):
    metrics: DashboardMetrics
    case_severity_distribution: dict[str, int] | None = None
    activity: list[DashboardActivityPoint] = Field(default_factory=list)
    recent_investigations: list[DashboardInvestigation] = Field(default_factory=list)
    priority_alerts: list[DashboardPriorityAlert] = Field(default_factory=list)
    data_sources: dict[str, DashboardSourceStatus]


@lru_cache(maxsize=1)
def get_agent():
    return create_agent()


@lru_cache(maxsize=1)
def get_orchestrator():
    return Orchestrator(agent=get_agent())


@lru_cache(maxsize=1)
def get_real_agent():
    return create_real_agent()


def get_conversation_store() -> SQLiteConversationStore:
    """Use the existing application SQLite file for persistent conversations."""
    return SQLiteConversationStore(get_config().observability_db_path)


@lru_cache(maxsize=1)
def get_support_policy_service() -> SupportPolicyService:
    """Resolve the dedicated Support policy capability from the composition root."""
    return create_support_policy_service()


def get_support_policy_reader_service(
    _principal: AuthenticatedPrincipal = Depends(get_support_principal),
) -> SupportPolicyService:
    return get_support_policy_service()


def get_support_policy_manager_service(
    _principal: AuthenticatedPrincipal = Depends(
        get_support_policy_manager_principal
    ),
) -> SupportPolicyService:
    return get_support_policy_service()


def get_support_policy_service_factory(
    _principal: AuthenticatedPrincipal = Depends(get_support_principal),
):
    """Defer service construction until after Support chat request screening."""
    return get_support_policy_service


def get_support_operations_service() -> SupportOperationsService:
    """Resolve the dedicated durable Support operations capability."""
    return create_support_operations_service()


_session_customer_ids: dict[tuple[str, str], tuple[str, str]] = {}


def _conversation_owner_id(principal: AuthenticatedPrincipal) -> str:
    return hashlib.sha256(
        f"vexux-conversation-owner:{principal.identity_key}".encode("utf-8")
    ).hexdigest()


def _conversation_dict(payload: ConversationPayload) -> dict[str, Any]:
    data = (
        payload.model_dump()
        if hasattr(payload, "model_dump")
        else payload.dict()
    )
    data["title"] = " ".join(data["title"].split())
    if not data["title"]:
        raise HTTPException(status_code=422, detail="Conversation title cannot be blank.")
    if len(data["messages"]) > 100:
        raise HTTPException(status_code=422, detail="Conversation exceeds the message limit.")
    return data


def _require_support_query_access(
    principal: AuthenticatedPrincipal,
    query: str,
    *,
    request_id: str | None = None,
    session_id: str | None = None,
    endpoint: str = "fraud_investigate",
) -> None:
    if principal.actor_id == "support_user" and is_support_customer_data_request(query):
        resolved_request_id = request_id or str(uuid.uuid4())
        message = "Customer-specific fraud investigations are not available to Support."
        failure = _failure_contract(
            resolved_request_id,
            "authorization",
            message,
            False,
        )
        emit_audit(make_event(
            "request_completed",
            request_id=resolved_request_id,
            session_id=session_id,
            status="failed",
            metadata={
                "endpoint": endpoint,
                "failure_category": "authorization",
                "actor_id": principal.actor_id,
                "sanitized_summary": message,
            },
        ))
        raise HTTPException(
            status_code=403,
            detail={
                "request_id": resolved_request_id,
                "session_id": session_id,
                "user_id": principal.actor_id,
                "success": False,
                "rag_references": [],
                "trace": [],
                "error": message,
                "failure": failure,
                "metadata": {
                    "failure_category": "authorization",
                    "authoritative": True,
                    "retryable": False,
                },
            },
        )


def _conversation_store_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ConversationNotFoundError):
        return HTTPException(status_code=404, detail="Conversation not found.")
    if isinstance(exc, ConversationConflictError):
        return HTTPException(status_code=409, detail="Conversation ID already exists.")
    if isinstance(exc, ConversationLimitError):
        return HTTPException(status_code=409, detail=str(exc))
    logger.exception("api.conversation.persistence_error", exc_info=exc)
    return HTTPException(
        status_code=503,
        detail="Conversation storage is unavailable.",
    )


def _serialize_response(response: AgentResponse) -> AgentRunResponse:
    metadata = response.metadata or {}
    trace = [
        redact_sensitive_data(asdict(item) if hasattr(item, "__dataclass_fields__") else item)
        for item in (response.trace or [])
    ]

    return AgentRunResponse(
        request_id=metadata.get("request_id", "unknown"),
        session_id=metadata.get("session_id"),
        user_id=metadata.get("user_id"),
        orchestration_id=metadata.get("orchestration_id"),
        success=response.success,
        output=redact_sensitive_data(response.output),
        error=redact_sensitive_data(response.error),
        trace=trace,
        metadata=redact_sensitive_data(metadata),
    )


def _run_agent_as_principal(
    agent,
    query: str,
    *,
    session_id: str,
    request_id: str,
    principal: AuthenticatedPrincipal,
):
    parameters = inspect.signature(agent.run).parameters
    accepts_kwargs = any(
        parameter.kind == inspect.Parameter.VAR_KEYWORD
        for parameter in parameters.values()
    )
    kwargs = {"session_id": session_id, "user_id": principal.actor_id}
    if "request_id" in parameters or accepts_kwargs:
        kwargs["request_id"] = request_id
    if "security_context" in parameters or accepts_kwargs:
        kwargs["security_context"] = principal.security_context
    try:
        return agent.run(query, **kwargs)
    except (HTTPException, PermissionError):
        raise
    except Exception:
        logger.exception(
            "api.fraud.agent_execution_error",
            extra={"request_id": request_id, "session_id": session_id},
        )
        category = "infrastructure"
        message = _FAILURE_MESSAGES[category]
        return AgentResponse(
            success=False,
            output=None,
            error=message,
            trace=[],
            metadata={
                "request_id": request_id,
                "session_id": session_id,
                "user_id": principal.actor_id,
                "failure_category": category,
                "retryable": False,
            },
        )


def _principal_session_id(
    session_id: str | None,
    principal: AuthenticatedPrincipal,
) -> str | None:
    if session_id is None:
        return None
    subject = principal.security_context.claims.get("subject")
    if not isinstance(subject, str) or not subject:
        raise HTTPException(status_code=401, detail="Authentication is required.")
    subject_key = hashlib.sha256(subject.encode("utf-8")).hexdigest()[:20]
    return f"{subject_key}:{session_id}"


@asynccontextmanager
async def lifespan(_application):
    auth_config = load_auth_config_from_env()
    validate_demo_auth_config(auth_config)
    initialize_demo_accounts(auth_config)
    yield
    if get_real_agent.cache_info().currsize:
        try:
            close_real_agent(get_real_agent())
        except Exception:
            logger.exception("api.fraud.resource_cleanup_error")
        finally:
            get_real_agent.cache_clear()


app = FastAPI(
    title="Vexux-AI Agent API",
    version="1.0.0",
    lifespan=lifespan,
)


@app.exception_handler(StarletteHTTPException)
async def audit_support_http_exception(
    request: Request,
    exc: StarletteHTTPException,
) -> Response:
    """Audit authenticated Support denials without recording request payloads."""
    auth = request.scope.get("auth")
    scopes = getattr(auth, "scopes", ())
    user = request.scope.get("user")
    route = request.scope.get("route")
    route_path = getattr(route, "path", request.url.path)
    is_conversation_owner_miss = (
        exc.status_code == 404
        and request.url.path.startswith("/api/v1/conversations/")
    )
    actor_id = (
        "support_user"
        if "fraud:support" in scopes
        else "investigator"
        if "fraud:investigator" in scopes
        else None
    )
    if (
        bool(getattr(user, "is_authenticated", False))
        and actor_id is not None
        and (exc.status_code == 403 or is_conversation_owner_miss)
    ):
        emit_audit(make_event(
            "authorization_denied",
            request_id=str(uuid.uuid4()),
            status="denied",
            resource_type="api_route",
            resource_name=route_path,
            action=request.method.lower(),
            metadata={
                "actor_id": actor_id,
                "http_status": exc.status_code,
                "reason": (
                    "conversation_missing_or_not_owned"
                    if is_conversation_owner_miss
                    else "forbidden"
                ),
            },
        ))
    if (
        bool(getattr(user, "is_authenticated", False))
        and actor_id is not None
        and exc.status_code in {403, 404}
        and request.url.path.startswith(
            ("/api/v1/support/cases", "/api/v1/support/escalations",
             "/api/v1/support/referrals", "/api/v1/investigator/referrals")
        )
    ):
        try:
            operations = create_support_operations_service()
            path_parts = request.url.path.rstrip("/").split("/")
            operations.store.record_audit(
                actor_id=str(
                    getattr(user, "username", None)
                    or getattr(user, "display_name", "unknown")
                ).casefold(),
                action="access_denied",
                resource_type="support_operations_route",
                resource_id=path_parts[-1] if len(path_parts) > 4 else "collection",
                outcome="denied",
                metadata={
                    "route": str(route_path),
                    "http_status": exc.status_code,
                    "method": request.method,
                },
            )
        except Exception as audit_error:
            logger.error(
                "api.support_operations_denial_audit_failed",
                extra={"error_type": type(audit_error).__name__},
            )
    return await http_exception_handler(request, exc)


app.add_middleware(DemoAuthenticationMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=DEMO_ORIGIN_REGEX,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "X-CSRF-Token"],
)


@app.get("/api/v1/auth/config", response_model=AuthConfigResponse)
def auth_configuration():
    config = load_auth_config_from_env()
    try:
        validate_demo_auth_config(config)
    except (DemoAuthConfigurationError, ValueError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    enabled = config.mode == "demo"
    return AuthConfigResponse(
        auth_mode=config.mode,
        demo_enabled=enabled,
        demo_shortcuts_enabled=(
            enabled
            and config.admin_username == "admin"
            and config.admin_password == "admin123"
            and config.support_username == "support"
            and config.support_password == "support123"
        ),
        synthetic_identities=(
            [config.admin_username, config.support_username]
            if enabled
            else []
        ),
    )


@app.post("/api/v1/auth/login", response_model=AuthSessionResponse)
def demo_login(payload: DemoLoginRequest, request: Request, response: Response):
    config = load_auth_config_from_env()
    try:
        validate_demo_auth_config(config)
    except (DemoAuthConfigurationError, ValueError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if config.mode != "demo":
        raise HTTPException(
            status_code=404,
            detail="Synthetic demo authentication is disabled.",
        )
    try:
        issued = issue_demo_session(payload.username, payload.password, config)
    except (DemoAuthConfigurationError, ValueError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if issued is None:
        raise HTTPException(status_code=401, detail="Invalid username or password.")
    token, session = issued
    revoke_demo_session(request.cookies.get("vexux_demo_session"))
    set_session_cookies(response, token, session, config)
    return AuthSessionResponse(
        user=AuthenticatedUserResponse(**session_public_payload(session)),
        csrf_token=session.csrf_token,
    )


@app.get("/api/v1/auth/session", response_model=AuthSessionResponse)
def current_demo_session(
    request: Request,
    _principal: AuthenticatedPrincipal = Depends(get_authenticated_principal),
):
    config = load_auth_config_from_env()
    try:
        validate_demo_auth_config(config)
    except (DemoAuthConfigurationError, ValueError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if config.mode != "demo":
        raise HTTPException(status_code=404, detail="Demo authentication is disabled.")
    session = request.scope.get("vexux.demo_session")
    if session is None:
        raise HTTPException(status_code=401, detail="Authentication is required.")
    return AuthSessionResponse(
        user=AuthenticatedUserResponse(**session_public_payload(session)),
        csrf_token=session.csrf_token,
    )


@app.post("/api/v1/auth/logout")
def demo_logout(
    request: Request,
    response: Response,
    _principal: AuthenticatedPrincipal = Depends(get_authenticated_principal),
):
    config = load_auth_config_from_env()
    token = request.cookies.get("vexux_demo_session")
    revoke_demo_session(token)
    delete_session_cookies(response, config)
    return {"logged_out": True}


@app.get("/api/v1/conversations", response_model=list[ConversationPayload])
def list_conversations(
    principal: AuthenticatedPrincipal = Depends(get_conversation_read_principal),
    store: SQLiteConversationStore = Depends(get_conversation_store),
):
    try:
        return store.ensure_for_owner(_conversation_owner_id(principal))
    except Exception as exc:
        raise _conversation_store_error(exc) from exc


@app.post(
    "/api/v1/conversations",
    response_model=ConversationPayload,
    status_code=201,
)
def create_conversation(
    payload: ConversationPayload,
    principal: AuthenticatedPrincipal = Depends(get_conversation_write_principal),
    store: SQLiteConversationStore = Depends(get_conversation_store),
):
    data = _conversation_dict(payload)
    try:
        return store.create_for_owner(
            _conversation_owner_id(principal),
            data,
        )
    except Exception as exc:
        raise _conversation_store_error(exc) from exc


@app.get(
    "/api/v1/conversations/{conversation_id}",
    response_model=ConversationPayload,
)
def get_conversation(
    conversation_id: str,
    principal: AuthenticatedPrincipal = Depends(get_conversation_read_principal),
    store: SQLiteConversationStore = Depends(get_conversation_store),
):
    try:
        return store.get_for_owner(_conversation_owner_id(principal), conversation_id)
    except Exception as exc:
        raise _conversation_store_error(exc) from exc


@app.put(
    "/api/v1/conversations/{conversation_id}",
    response_model=ConversationPayload,
)
def update_conversation(
    conversation_id: str,
    payload: ConversationPayload,
    principal: AuthenticatedPrincipal = Depends(get_conversation_write_principal),
    store: SQLiteConversationStore = Depends(get_conversation_store),
):
    if payload.id != conversation_id:
        raise HTTPException(status_code=422, detail="Conversation ID does not match the URL.")
    data = _conversation_dict(payload)
    try:
        return store.update_for_owner(
            _conversation_owner_id(principal),
            conversation_id,
            data,
        )
    except Exception as exc:
        raise _conversation_store_error(exc) from exc


@app.patch(
    "/api/v1/conversations/{conversation_id}/title",
    response_model=ConversationPayload,
)
def rename_conversation(
    conversation_id: str,
    payload: ConversationRenameRequest,
    principal: AuthenticatedPrincipal = Depends(get_conversation_write_principal),
    store: SQLiteConversationStore = Depends(get_conversation_store),
):
    title = " ".join(payload.title.split())
    if not title:
        raise HTTPException(status_code=422, detail="Conversation title cannot be blank.")
    try:
        return store.rename_for_owner(
            _conversation_owner_id(principal),
            conversation_id,
            title,
            datetime.now(timezone.utc).isoformat(),
        )
    except Exception as exc:
        raise _conversation_store_error(exc) from exc


@app.post(
    "/api/v1/conversations/{conversation_id}/messages",
    response_model=ConversationPayload,
)
def append_conversation_message(
    conversation_id: str,
    payload: ConversationMessagePayload,
    principal: AuthenticatedPrincipal = Depends(get_conversation_write_principal),
    store: SQLiteConversationStore = Depends(get_conversation_store),
):
    message = (
        payload.model_dump(exclude_none=True)
        if hasattr(payload, "model_dump")
        else payload.dict(exclude_none=True)
    )
    try:
        return store.append_message_for_owner(
            _conversation_owner_id(principal),
            conversation_id,
            message,
            datetime.now(timezone.utc).isoformat(),
        )
    except Exception as exc:
        raise _conversation_store_error(exc) from exc


@app.delete(
    "/api/v1/conversations/{conversation_id}",
    status_code=204,
)
def delete_conversation(
    conversation_id: str,
    principal: AuthenticatedPrincipal = Depends(get_conversation_write_principal),
    store: SQLiteConversationStore = Depends(get_conversation_store),
):
    try:
        store.delete_for_owner(_conversation_owner_id(principal), conversation_id)
    except Exception as exc:
        raise _conversation_store_error(exc) from exc
    return Response(status_code=204)


@app.post("/api/v1/support/chat", response_model=SupportChatResponse)
def support_chat(
    payload: SupportChatRequest,
    principal: AuthenticatedPrincipal = Depends(get_support_principal),
    service_factory=Depends(get_support_policy_service_factory),
):
    """Answer Support policy questions only from approved Support documents."""
    request_id = str(uuid.uuid4())
    if is_support_customer_data_request(payload.query):
        raise HTTPException(
            status_code=403,
            detail="Support access is limited to general guidance.",
        )
    emit_audit(make_event(
        "request_started",
        request_id=request_id,
        status="started",
        metadata={"endpoint": "support_chat", "actor_id": principal.actor_id},
    ))
    try:
        result = service_factory().answer(payload.query)
    except SupportPolicyInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SupportPolicyIndexError as exc:
        emit_audit(make_event(
            "request_failed",
            request_id=request_id,
            status="failed",
            metadata={
                "endpoint": "support_chat",
                "actor_id": principal.actor_id,
                "failure_category": "retrieval_failed",
            },
        ))
        raise HTTPException(
            status_code=503,
            detail="Approved policy retrieval is temporarily unavailable.",
        ) from exc
    except SupportPolicyGenerationError as exc:
        emit_audit(make_event(
            "request_failed",
            request_id=request_id,
            status="failed",
            metadata={
                "endpoint": "support_chat",
                "actor_id": principal.actor_id,
                "failure_category": "response_generation_failed",
            },
        ))
        raise HTTPException(
            status_code=503,
            detail="The Support policy answer could not be generated.",
        ) from exc
    except sqlite3.Error as exc:
        emit_audit(make_event(
            "request_failed",
            request_id=request_id,
            status="failed",
            metadata={
                "endpoint": "support_chat",
                "actor_id": principal.actor_id,
                "failure_category": "policy_store_unavailable",
            },
        ))
        raise HTTPException(
            status_code=503,
            detail="The Support policy library is temporarily unavailable.",
        ) from exc

    emit_audit(make_event(
        "request_completed",
        request_id=request_id,
        status="completed",
        metadata={
            "endpoint": "support_chat",
            "actor_id": principal.actor_id,
            "response_kind": result["status"],
            "citation_count": len(result["citations"]),
        },
    ))
    return SupportChatResponse(
        request_id=request_id,
        success=True,
        output=result["output"],
        status=result["status"],
        citations=result["citations"],
    )


@app.get(
    "/api/v1/support/overview",
    response_model=SupportOverviewResponse,
)
def support_overview(
    principal: AuthenticatedPrincipal = Depends(
        get_support_conversation_read_principal
    ),
    store: SQLiteConversationStore = Depends(get_conversation_store),
    policy_service: SupportPolicyService = Depends(
        get_support_policy_reader_service
    ),
    operations: SupportOperationsService = Depends(get_support_operations_service),
):
    """Return Support-only availability and activity for the current subject."""
    try:
        conversations = store.list_for_owner(_conversation_owner_id(principal))
    except Exception as exc:
        raise _conversation_store_error(exc) from exc
    try:
        policy_overview = policy_service.overview()
    except sqlite3.Error as exc:
        raise HTTPException(
            status_code=503,
            detail="The Support policy library is temporarily unavailable.",
        ) from exc

    recent_activity = [
        {
            "title": conversation["title"],
            "updated_at": conversation["updatedAt"],
        }
        for conversation in conversations
        if conversation["messages"]
    ][:5]
    try:
        operations_overview = operations.get_overview(principal.identity_key)
    except sqlite3.Error as exc:
        raise _support_operations_http_error(exc) from exc
    recent_activity = sorted(
        recent_activity + operations_overview["recent_activity"],
        key=lambda item: item["updated_at"],
        reverse=True,
    )[:5]
    emit_audit(make_event(
        "support_overview_viewed",
        request_id=str(uuid.uuid4()),
        status="completed",
        metadata={"endpoint": "support_overview", "actor_id": principal.actor_id},
    ))
    return SupportOverviewResponse(
        conversation_count=len(conversations),
        case_count=operations_overview["case_count"],
        open_case_count=operations_overview["open_case_count"],
        pending_escalation_count=operations_overview["pending_escalation_count"],
        active_referral_count=operations_overview["active_referral_count"],
        recent_activity=recent_activity,
        customer_lookup_state="pending_approval",
        policy_library_state=policy_overview["policy_library_state"],
        knowledge_retrieval_state=policy_overview["knowledge_retrieval_state"],
        approved_policy_count=policy_overview["approved_policy_count"],
    )


def _support_policy_http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, PolicyDocumentNotFoundError):
        return HTTPException(
            status_code=404,
            detail="The requested policy document was not found.",
        )
    if isinstance(exc, DuplicatePolicyDocumentError):
        return HTTPException(
            status_code=409,
            detail="Identical policy document content is already registered.",
        )
    if isinstance(exc, (SupportPolicyInputError, PolicyDocumentLimitError)):
        return HTTPException(status_code=422, detail=str(exc))
    if isinstance(exc, SupportPolicyIndexError):
        return HTTPException(
            status_code=503,
            detail="The approved policy index is temporarily unavailable.",
        )
    if isinstance(exc, sqlite3.Error):
        return HTTPException(
            status_code=503,
            detail="The Support policy library is temporarily unavailable.",
        )
    raise exc


def _audit_support_policy_action(
    principal: AuthenticatedPrincipal,
    action: str,
    *,
    status: str = "completed",
) -> None:
    emit_audit(make_event(
        f"support_policy_document_{action}",
        request_id=str(uuid.uuid4()),
        status=status,
        resource_type="support_policy_library",
        resource_name="approved_policy_collection",
        action=action,
        metadata={"actor_id": principal.actor_id},
    ))


@app.get(
    "/api/v1/support/policies",
    response_model=SupportPolicyDocumentList,
)
def list_support_policy_documents(
    query: str | None = Query(default=None, max_length=100),
    principal: AuthenticatedPrincipal = Depends(get_support_principal),
    service: SupportPolicyService = Depends(get_support_policy_reader_service),
):
    manager = "support:policy:manage" in principal.scopes
    try:
        documents = service.list_documents(manager=manager, query=query)
    except sqlite3.Error as exc:
        raise _support_policy_http_error(exc) from exc
    return SupportPolicyDocumentList(
        documents=documents,
        manager_mode=manager,
    )


@app.get(
    "/api/v1/support/policies/search",
    response_model=SupportPolicySearchResponse,
)
def search_support_policy_documents(
    query: str = Query(min_length=1, max_length=MAX_QUERY_LENGTH),
    top_k: int = Query(default=3, ge=1, le=10),
    document_id: str | None = Query(default=None, max_length=64),
    _principal: AuthenticatedPrincipal = Depends(get_support_principal),
    service: SupportPolicyService = Depends(get_support_policy_reader_service),
):
    try:
        results = service.search(query, top_k=top_k, document_id=document_id)
    except (SupportPolicyInputError, SupportPolicyIndexError, sqlite3.Error) as exc:
        raise _support_policy_http_error(exc) from exc
    return SupportPolicySearchResponse(results=results)


@app.get(
    "/api/v1/support/policies/{document_id}",
    response_model=SupportPolicyDocumentDetail,
)
def get_support_policy_document(
    document_id: str,
    principal: AuthenticatedPrincipal = Depends(get_support_principal),
    service: SupportPolicyService = Depends(get_support_policy_reader_service),
):
    manager = "support:policy:manage" in principal.scopes
    try:
        return SupportPolicyDocumentDetail(
            **service.get_document(document_id, manager=manager)
        )
    except (PolicyDocumentNotFoundError, sqlite3.Error) as exc:
        raise _support_policy_http_error(exc) from exc


@app.post(
    "/api/v1/support/policies",
    response_model=SupportPolicyManagementResponse,
    status_code=201,
)
def upload_support_policy_document(
    payload: SupportPolicyUploadRequest,
    principal: AuthenticatedPrincipal = Depends(
        get_support_policy_manager_principal
    ),
    service: SupportPolicyService = Depends(get_support_policy_manager_service),
):
    try:
        document = service.upload(
            filename=payload.filename,
            title=payload.title,
            version=payload.version,
            content=payload.content,
        )
    except (
        SupportPolicyInputError,
        DuplicatePolicyDocumentError,
        PolicyDocumentLimitError,
        sqlite3.Error,
    ) as exc:
        raise _support_policy_http_error(exc) from exc
    _audit_support_policy_action(principal, "uploaded")
    return SupportPolicyManagementResponse(document=document)


@app.put(
    "/api/v1/support/policies/{document_id}",
    response_model=SupportPolicyManagementResponse,
)
def replace_support_policy_document(
    document_id: str,
    payload: SupportPolicyUploadRequest,
    principal: AuthenticatedPrincipal = Depends(
        get_support_policy_manager_principal
    ),
    service: SupportPolicyService = Depends(get_support_policy_manager_service),
):
    try:
        document = service.replace(
            document_id,
            filename=payload.filename,
            title=payload.title,
            version=payload.version,
            content=payload.content,
        )
    except (
        SupportPolicyInputError,
        DuplicatePolicyDocumentError,
        PolicyDocumentNotFoundError,
        SupportPolicyIndexError,
        sqlite3.Error,
    ) as exc:
        raise _support_policy_http_error(exc) from exc
    _audit_support_policy_action(principal, "replaced")
    return SupportPolicyManagementResponse(document=document)


@app.post(
    "/api/v1/support/policies/{document_id}/approve",
    response_model=SupportPolicyManagementResponse,
)
def approve_support_policy_document(
    document_id: str,
    principal: AuthenticatedPrincipal = Depends(
        get_support_policy_manager_principal
    ),
    service: SupportPolicyService = Depends(get_support_policy_manager_service),
):
    try:
        document = service.approve(
            document_id,
            approved_by=principal.identity_key,
        )
    except (
        PolicyDocumentNotFoundError,
        SupportPolicyIndexError,
        sqlite3.Error,
    ) as exc:
        _audit_support_policy_action(principal, "approval_failed", status="failed")
        raise _support_policy_http_error(exc) from exc
    _audit_support_policy_action(principal, "approved")
    return SupportPolicyManagementResponse(document=document)


@app.post(
    "/api/v1/support/policies/{document_id}/reindex",
    response_model=SupportPolicyManagementResponse,
)
def reindex_support_policy_document(
    document_id: str,
    principal: AuthenticatedPrincipal = Depends(
        get_support_policy_manager_principal
    ),
    service: SupportPolicyService = Depends(get_support_policy_manager_service),
):
    try:
        document = service.manager_reindex(document_id)
    except (
        PolicyDocumentNotFoundError,
        SupportPolicyInputError,
        SupportPolicyIndexError,
        sqlite3.Error,
    ) as exc:
        _audit_support_policy_action(principal, "reindex_failed", status="failed")
        raise _support_policy_http_error(exc) from exc
    _audit_support_policy_action(principal, "reindexed")
    return SupportPolicyManagementResponse(document=document)


@app.delete(
    "/api/v1/support/policies/{document_id}",
    status_code=204,
)
def delete_support_policy_document(
    document_id: str,
    principal: AuthenticatedPrincipal = Depends(
        get_support_policy_manager_principal
    ),
    service: SupportPolicyService = Depends(get_support_policy_manager_service),
):
    try:
        service.delete(document_id)
    except (PolicyDocumentNotFoundError, SupportPolicyIndexError, sqlite3.Error) as exc:
        _audit_support_policy_action(principal, "deletion_failed", status="failed")
        raise _support_policy_http_error(exc) from exc
    _audit_support_policy_action(principal, "deleted")
    return Response(status_code=204)


def _support_operations_http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, OperationsNotFoundError):
        return HTTPException(
            status_code=404,
            detail="The requested Support operations record was not found.",
        )
    if isinstance(exc, OperationsConflictError):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, PermissionError):
        return HTTPException(
            status_code=403,
            detail="The requested Support operations action is not authorized.",
        )
    if isinstance(exc, SupportOperationsInputError):
        return HTTPException(status_code=422, detail=str(exc))
    if isinstance(exc, sqlite3.Error):
        logger.error(
            "api.support_operations_store_error",
            extra={"error_type": type(exc).__name__},
        )
        return HTTPException(
            status_code=503,
            detail="Support operations are temporarily unavailable.",
        )
    raise exc


@app.get(
    "/api/v1/support/referral-categories",
    response_model=SupportReferralCategoriesResponse,
)
def support_referral_categories(
    _principal: AuthenticatedPrincipal = Depends(get_support_principal),
):
    return SupportReferralCategoriesResponse(
        categories=list(get_config().support_fraud_referral_categories)
    )


@app.get(
    "/api/v1/support/escalation-recipients",
    response_model=SupportEscalationRecipientsResponse,
)
def support_escalation_recipients(
    _principal: AuthenticatedPrincipal = Depends(get_support_principal),
):
    return SupportEscalationRecipientsResponse(
        recipients=list(get_config().support_escalation_recipients)
    )


@app.get(
    "/api/v1/support/cases",
    response_model=SupportCaseListResponse,
)
def list_support_cases(
    status: Literal["open", "in_progress", "pending", "resolved", "closed"] | None = None,
    priority: Literal["low", "normal", "high", "urgent"] | None = None,
    assigned_to: str | None = Query(default=None, max_length=128),
    escalation_status: Literal["pending", "acknowledged", "resolved"] | None = None,
    referral_status: Literal[
        "submitted", "under_review", "accepted", "rejected",
        "more_information_requested", "completed",
    ] | None = None,
    query: str | None = Query(default=None, max_length=100),
    principal: AuthenticatedPrincipal = Depends(get_support_principal),
    service: SupportOperationsService = Depends(get_support_operations_service),
):
    try:
        cases = service.list_cases(
            principal.identity_key,
            status=status,
            priority=priority,
            assigned_to=assigned_to,
            escalation_status=escalation_status,
            referral_status=referral_status,
            query=query,
        )
    except (SupportOperationsInputError, sqlite3.Error) as exc:
        raise _support_operations_http_error(exc) from exc
    return SupportCaseListResponse(cases=cases)


@app.post(
    "/api/v1/support/cases",
    response_model=SupportCaseDetailResponse,
    status_code=201,
)
def create_support_case(
    payload: SupportCaseCreateRequest,
    principal: AuthenticatedPrincipal = Depends(get_support_principal),
    service: SupportOperationsService = Depends(get_support_operations_service),
):
    try:
        case = service.create_case(
            principal.identity_key,
            title=payload.title,
            description=payload.description,
            category=payload.category,
            priority=payload.priority,
        )
    except (SupportOperationsInputError, sqlite3.Error) as exc:
        raise _support_operations_http_error(exc) from exc
    return case


@app.get(
    "/api/v1/support/cases/{case_id}",
    response_model=SupportCaseDetailResponse,
)
def get_support_case(
    case_id: str,
    principal: AuthenticatedPrincipal = Depends(get_support_principal),
    service: SupportOperationsService = Depends(get_support_operations_service),
):
    try:
        return service.get_case(case_id, principal.identity_key)
    except (OperationsNotFoundError, SupportOperationsInputError, sqlite3.Error) as exc:
        raise _support_operations_http_error(exc) from exc


@app.patch(
    "/api/v1/support/cases/{case_id}",
    response_model=SupportCaseDetailResponse,
)
def update_support_case(
    case_id: str,
    payload: SupportCaseUpdateRequest,
    principal: AuthenticatedPrincipal = Depends(get_support_principal),
    service: SupportOperationsService = Depends(get_support_operations_service),
):
    try:
        return service.update_case(
            case_id,
            principal.identity_key,
            **payload.model_dump(exclude_unset=True),
        )
    except (
        OperationsNotFoundError,
        OperationsConflictError,
        SupportOperationsInputError,
        sqlite3.Error,
    ) as exc:
        raise _support_operations_http_error(exc) from exc


@app.post(
    "/api/v1/support/cases/{case_id}/assignment",
    response_model=SupportCaseDetailResponse,
)
def assign_support_case(
    case_id: str,
    payload: SupportCaseAssignmentRequest,
    principal: AuthenticatedPrincipal = Depends(get_support_principal),
    service: SupportOperationsService = Depends(get_support_operations_service),
):
    try:
        return service.assign_case(
            case_id,
            principal.identity_key,
            payload.assignee_id,
            principal.scopes,
        )
    except (
        OperationsNotFoundError,
        OperationsConflictError,
        SupportOperationsInputError,
        PermissionError,
        sqlite3.Error,
    ) as exc:
        raise _support_operations_http_error(exc) from exc


@app.post(
    "/api/v1/support/cases/{case_id}/notes",
    response_model=dict[str, Any],
    status_code=201,
)
def add_support_case_note(
    case_id: str,
    payload: SupportCaseNoteRequest,
    principal: AuthenticatedPrincipal = Depends(get_support_principal),
    service: SupportOperationsService = Depends(get_support_operations_service),
):
    try:
        return service.add_note(case_id, principal.identity_key, payload.content)
    except (
        OperationsNotFoundError,
        SupportOperationsInputError,
        sqlite3.Error,
    ) as exc:
        raise _support_operations_http_error(exc) from exc


@app.post(
    "/api/v1/support/cases/{case_id}/escalations",
    response_model=dict[str, Any],
    status_code=201,
)
def create_support_escalation(
    case_id: str,
    payload: SupportCaseEscalationRequest,
    principal: AuthenticatedPrincipal = Depends(get_support_principal),
    service: SupportOperationsService = Depends(get_support_operations_service),
):
    try:
        return service.create_escalation(
            case_id,
            principal.identity_key,
            reason=payload.reason,
            recipient_id=payload.recipient_id,
        )
    except (
        OperationsNotFoundError,
        OperationsConflictError,
        SupportOperationsInputError,
        sqlite3.Error,
    ) as exc:
        raise _support_operations_http_error(exc) from exc


@app.post(
    "/api/v1/support/escalations/{escalation_id}/acknowledge",
    response_model=dict[str, Any],
)
def acknowledge_support_escalation(
    escalation_id: str,
    principal: AuthenticatedPrincipal = Depends(get_support_principal),
    service: SupportOperationsService = Depends(get_support_operations_service),
):
    try:
        return service.transition_escalation(
            escalation_id,
            principal.identity_key,
            "acknowledged",
            principal.scopes,
        )
    except (
        OperationsNotFoundError,
        OperationsConflictError,
        SupportOperationsInputError,
        PermissionError,
        sqlite3.Error,
    ) as exc:
        raise _support_operations_http_error(exc) from exc


@app.post(
    "/api/v1/support/escalations/{escalation_id}/resolve",
    response_model=dict[str, Any],
)
def resolve_support_escalation(
    escalation_id: str,
    principal: AuthenticatedPrincipal = Depends(get_support_principal),
    service: SupportOperationsService = Depends(get_support_operations_service),
):
    try:
        return service.transition_escalation(
            escalation_id,
            principal.identity_key,
            "resolved",
            principal.scopes,
        )
    except (
        OperationsNotFoundError,
        OperationsConflictError,
        SupportOperationsInputError,
        PermissionError,
        sqlite3.Error,
    ) as exc:
        raise _support_operations_http_error(exc) from exc


@app.post(
    "/api/v1/support/cases/{case_id}/referrals",
    response_model=SupportReferralCreationResponse,
    status_code=201,
)
def create_support_referral(
    case_id: str,
    payload: SupportReferralCreateRequest,
    principal: AuthenticatedPrincipal = Depends(get_support_principal),
    service: SupportOperationsService = Depends(get_support_operations_service),
):
    try:
        referral = service.create_referral(
            case_id,
            principal.identity_key,
            reason=payload.reason,
            category=payload.category,
            contextual_summary=payload.contextual_summary,
        )
    except (
        OperationsNotFoundError,
        OperationsConflictError,
        SupportOperationsInputError,
        sqlite3.Error,
    ) as exc:
        raise _support_operations_http_error(exc) from exc
    return SupportReferralCreationResponse(referral=referral)


@app.get(
    "/api/v1/support/cases/{case_id}/referrals",
    response_model=SupportReferralListResponse,
)
def list_support_case_referrals(
    case_id: str,
    principal: AuthenticatedPrincipal = Depends(get_support_principal),
    service: SupportOperationsService = Depends(get_support_operations_service),
):
    try:
        referrals = service.list_referrals_for_case(
            case_id,
            principal.identity_key,
        )
    except (OperationsNotFoundError, SupportOperationsInputError, sqlite3.Error) as exc:
        raise _support_operations_http_error(exc) from exc
    return SupportReferralListResponse(referrals=referrals)


@app.post(
    "/api/v1/support/referrals/{referral_id}/responses",
    response_model=SupportReferralCreationResponse,
)
def respond_to_support_referral(
    referral_id: str,
    payload: SupportReferralResponseRequest,
    principal: AuthenticatedPrincipal = Depends(get_support_principal),
    service: SupportOperationsService = Depends(get_support_operations_service),
):
    try:
        referral = service.respond_to_referral(
            referral_id,
            principal.identity_key,
            payload.response,
        )
    except (
        OperationsNotFoundError,
        OperationsConflictError,
        SupportOperationsInputError,
        sqlite3.Error,
    ) as exc:
        raise _support_operations_http_error(exc) from exc
    return SupportReferralCreationResponse(referral=referral)


@app.get(
    "/api/v1/investigator/referrals",
    response_model=InvestigatorReferralListResponse,
)
def list_investigator_referrals(
    status: Literal[
        "submitted", "under_review", "accepted", "rejected",
        "more_information_requested", "completed",
    ] | None = None,
    principal: AuthenticatedPrincipal = Depends(get_investigator_principal),
    service: SupportOperationsService = Depends(get_support_operations_service),
):
    try:
        referrals = service.list_investigator_referrals(
            principal.identity_key,
            status=status,
        )
    except (SupportOperationsInputError, sqlite3.Error) as exc:
        raise _support_operations_http_error(exc) from exc
    return InvestigatorReferralListResponse(referrals=referrals)


@app.get(
    "/api/v1/investigator/referrals/{referral_id}",
    response_model=InvestigatorReferralDetailResponse,
)
def get_investigator_referral(
    referral_id: str,
    principal: AuthenticatedPrincipal = Depends(get_investigator_principal),
    service: SupportOperationsService = Depends(get_support_operations_service),
):
    try:
        return service.get_investigator_referral(
            referral_id,
            principal.identity_key,
        )
    except (OperationsNotFoundError, SupportOperationsInputError, sqlite3.Error) as exc:
        raise _support_operations_http_error(exc) from exc


def _investigator_referral_action(
    referral_id: str,
    action: str,
    reason: str | None,
    principal: AuthenticatedPrincipal,
    service: SupportOperationsService,
) -> dict[str, Any]:
    try:
        service.transition_referral(
            referral_id,
            principal.identity_key,
            event_type=action,
            message=reason,
            investigator_id=(
                principal.identity_key if action != "complete" else None
            ),
        )
        return service.get_investigator_referral(
            referral_id,
            principal.identity_key,
        )
    except (
        OperationsNotFoundError,
        OperationsConflictError,
        SupportOperationsInputError,
        sqlite3.Error,
    ) as exc:
        raise _support_operations_http_error(exc) from exc


@app.post(
    "/api/v1/investigator/referrals/{referral_id}/review",
    response_model=InvestigatorReferralDetailResponse,
)
def start_investigator_referral_review(
    referral_id: str,
    principal: AuthenticatedPrincipal = Depends(get_investigator_principal),
    service: SupportOperationsService = Depends(get_support_operations_service),
):
    return _investigator_referral_action(
        referral_id,
        "start_review",
        None,
        principal,
        service,
    )


@app.post(
    "/api/v1/investigator/referrals/{referral_id}/accept",
    response_model=InvestigatorReferralDetailResponse,
)
def accept_investigator_referral(
    referral_id: str,
    principal: AuthenticatedPrincipal = Depends(get_investigator_principal),
    service: SupportOperationsService = Depends(get_support_operations_service),
):
    return _investigator_referral_action(
        referral_id,
        "accept",
        None,
        principal,
        service,
    )


@app.post(
    "/api/v1/investigator/referrals/{referral_id}/reject",
    response_model=InvestigatorReferralDetailResponse,
)
def reject_investigator_referral(
    referral_id: str,
    payload: InvestigatorReferralActionRequest,
    principal: AuthenticatedPrincipal = Depends(get_investigator_principal),
    service: SupportOperationsService = Depends(get_support_operations_service),
):
    return _investigator_referral_action(
        referral_id,
        "reject",
        payload.reason,
        principal,
        service,
    )


@app.post(
    "/api/v1/investigator/referrals/{referral_id}/request-information",
    response_model=InvestigatorReferralDetailResponse,
)
def request_investigator_referral_information(
    referral_id: str,
    payload: InvestigatorReferralActionRequest,
    principal: AuthenticatedPrincipal = Depends(get_investigator_principal),
    service: SupportOperationsService = Depends(get_support_operations_service),
):
    return _investigator_referral_action(
        referral_id,
        "request_information",
        payload.reason,
        principal,
        service,
    )


@app.post(
    "/api/v1/investigator/referrals/{referral_id}/complete",
    response_model=InvestigatorReferralDetailResponse,
)
def complete_investigator_referral(
    referral_id: str,
    principal: AuthenticatedPrincipal = Depends(get_investigator_principal),
    service: SupportOperationsService = Depends(get_support_operations_service),
):
    return _investigator_referral_action(
        referral_id,
        "complete",
        None,
        principal,
        service,
    )


@app.post(
    "/api/v1/investigator/referrals/{referral_id}/assignment",
    response_model=InvestigatorReferralDetailResponse,
)
def assign_investigator_referral(
    referral_id: str,
    payload: InvestigatorReferralAssignmentRequest,
    principal: AuthenticatedPrincipal = Depends(get_investigator_principal),
    service: SupportOperationsService = Depends(get_support_operations_service),
):
    try:
        service.assign_referral(
            referral_id,
            principal.identity_key,
            payload.investigator_id,
            principal.scopes,
        )
        return service.get_investigator_referral(
            referral_id,
            payload.investigator_id,
        )
    except (
        OperationsNotFoundError,
        OperationsConflictError,
        SupportOperationsInputError,
        PermissionError,
        sqlite3.Error,
    ) as exc:
        raise _support_operations_http_error(exc) from exc


@app.post("/api/v1/agent/run", response_model=LegacyAgentRunResponse)
def run_agent(
    payload: AgentRunRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_investigator_principal),
):
    request_id = str(uuid.uuid4())
    _require_support_query_access(
        principal,
        payload.query,
        request_id=request_id,
        session_id=payload.session_id,
        endpoint="agent",
    )
    principal.require_customer_access(_extract_customer_ids(payload.query, None))
    agent = get_agent()
    logger.info(
        "api.agent.request",
        extra={
            "session_id": payload.session_id,
            "user_id": principal.actor_id,
            "path": request.url.path,
        },
    )

    emit_audit(make_event("request_started", request_id=request_id, session_id=payload.session_id, status="started", metadata={"endpoint": "agent", "actor_id": principal.actor_id}))
    try:
        run_kwargs = {
            "session_id": _principal_session_id(payload.session_id, principal),
            "user_id": principal.actor_id,
        }
        run_parameters = inspect.signature(agent.run).parameters
        accepts_kwargs = any(
            parameter.kind == inspect.Parameter.VAR_KEYWORD
            for parameter in run_parameters.values()
        )
        if "request_id" in run_parameters or accepts_kwargs:
            run_kwargs["request_id"] = request_id
        if "security_context" in run_parameters or accepts_kwargs:
            run_kwargs["security_context"] = principal.security_context
        response = agent.run(payload.query, **run_kwargs)
    except Exception as exc:
        logger.exception(
            "api.agent.unhandled_error",
            extra={
                "session_id": payload.session_id,
                "user_id": principal.actor_id,
            },
        )
        raise HTTPException(
            status_code=500,
            detail="Agent execution failed.",
        ) from exc

    serialized = _serialize_response(response)
    if serialized.request_id == "unknown":
        serialized.request_id = request_id
    serialized.user_id = principal.actor_id
    serialized.session_id = payload.session_id
    emit_audit(make_event("request_completed", request_id=serialized.request_id, session_id=payload.session_id, status="completed" if serialized.success else "failed", metadata={"endpoint": "agent"}))
    return serialized


@app.post("/api/v1/orchestrator/run", response_model=AgentRunResponse)
def run_orchestrator(
    payload: AgentRunRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_investigator_principal),
    orchestrator=Depends(get_orchestrator),
):
    principal.require_global_customer_access()
    request_id = str(uuid.uuid4())
    logger.info(
        "api.orchestrator.request",
        extra={"request_id": request_id, "path": request.url.path},
    )
    orchestration_request = payload.model_dump(exclude_none=True) if hasattr(payload, "model_dump") else payload.dict(exclude_none=True)
    emit_audit(make_event("request_started", request_id=request_id, session_id=payload.session_id, status="started", metadata={"endpoint": "orchestrator"}))
    try:
        response = orchestrator.run(
            orchestration_request,
            session_id=_principal_session_id(payload.session_id, principal),
            user_id=principal.actor_id,
        )
    except Exception as exc:
        logger.exception("api.orchestrator.unhandled_error")
        raise HTTPException(status_code=500, detail="Orchestrator execution failed.") from exc

    serialized = _serialize_response(response)
    if serialized.request_id == "unknown":
        serialized.request_id = request_id
    serialized.user_id = principal.actor_id
    serialized.session_id = payload.session_id
    emit_audit(make_event("request_completed", request_id=request_id, session_id=payload.session_id, orchestration_id=serialized.orchestration_id, status="completed" if serialized.success else "failed", metadata={"endpoint": "orchestrator"}))
    return serialized


def _extract_customer_ids(query: str, supplied: Optional[str]) -> list[str]:
    """Extract all supported identifier-shaped entities in query order."""
    return find_customer_ids(query, supplied)


def _extract_customer_id(query: str, supplied: Optional[str]) -> Optional[str]:
    identifiers = _extract_customer_ids(query, supplied)
    return identifiers[0] if identifiers else None


def _parse_evidence_content(content: str) -> Any:
    try:
        return json.loads(content)
    except (TypeError, json.JSONDecodeError):
        try:
            return ast.literal_eval(content)
        except (ValueError, SyntaxError):
            return None


def _investigation_activity(
    trace: list[dict[str, Any]],
    request_id: str,
) -> list[dict[str, Any]]:
    """Project sanitized audit events into a compact, evidence-backed timeline."""
    activity = []
    for event in trace:
        if not isinstance(event, dict):
            continue
        if event.get("request_id") != request_id:
            continue
        event_type = event.get("event_type")
        if not isinstance(event_type, str) or not event_type:
            continue
        item = {
            "event_type": event_type,
            "stage": (
                "Request outcome"
                if event_type == "request_completed"
                else event_type.replace("_", " ").replace(".", " ").capitalize()
            ),
        }
        for field in (
            "timestamp",
            "status",
            "task_id",
            "resource_name",
            "action",
            "duration_ms",
        ):
            value = event.get(field)
            if value is not None:
                item[field] = value
        activity.append(redact_sensitive_data(item))
    return activity


def _build_investigation_payload(
    result,
    request_id: str,
    rag_references: list[dict[str, Any]] | None = None,
    trace: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    payload = result.as_dict()
    evidence_items = payload.pop("evidence", [])
    transactions: list[dict[str, Any]] = []
    alerts: list[dict[str, Any]] = []
    investigations: list[dict[str, Any]] = []
    graph_relationships: list[dict[str, Any]] = []
    graph_nodes: list[dict[str, Any]] = []

    for item in evidence_items:
        metadata = item.get("metadata") or {}
        step_id = metadata.get("step_id")
        parsed = _parse_evidence_content(item.get("content", ""))
        if not isinstance(parsed, dict):
            continue
        results = parsed.get("results") if isinstance(parsed.get("results"), list) else None
        if step_id == "transactions" and results:
            transactions.extend(results)
        elif step_id == "alerts" and results:
            alerts.extend(results)
        elif step_id == "investigations" and results:
            investigations.extend(results)
        elif step_id in {"resolve_subject", "customer_context", "fraud_context", "related_entities"}:
            if step_id == "resolve_subject":
                resolved_node = parsed.get("result")
                if isinstance(resolved_node, dict):
                    graph_nodes.append(resolved_node)
            elif results:
                for record in results:
                    relationship = record.get("relationship")
                    node = record.get("node")
                    if isinstance(relationship, dict):
                        graph_relationships.append({
                            "id": relationship.get("id"),
                            "source": relationship.get("source"),
                            "target": relationship.get("target"),
                            "type": relationship.get("type"),
                            "properties": relationship.get("properties") or {},
                            "direction": record.get("direction"),
                        })
                    if isinstance(node, dict):
                        graph_nodes.append(node)

    relational_evidence = {
        "transactions": transactions,
        "fraud_alerts": alerts,
        "investigation_records": investigations,
    }
    return {
        "summary": {
            "customer_id": payload["subject"]["customer_id"],
            "customer_name": payload["subject"].get("name"),
            "risk_assessment": payload["risk_assessment"],
            "status": payload["status"],
            "evidence_availability": payload["evidence_availability"],
            "unavailable_resources": payload["unavailable_resources"],
            "narrative": payload["narrative"],
            "findings": payload["findings"],
            "contributing_signals": payload["contributing_signals"],
            "resources_consulted": payload["resources_consulted"],
            "metadata": payload["metadata"],
        },
        "sqlite": relational_evidence,
        "mysql": relational_evidence,
        "neo4j": {
            "nodes": graph_nodes,
            "relationships": graph_relationships,
        },
        "rag_references": rag_references or [],
        "narrative": payload["narrative"],
        "evidence": evidence_items,
        "deterministic_assessment": (
            payload["status"] == "complete"
            and payload["risk_assessment"] is not None
        ),
        "request_id": request_id,
        "activity": _investigation_activity(trace or [], request_id),
    }


def _serialize_trace(request_id: str) -> list[dict[str, Any]]:
    events = []
    for event in get_events():
        if event.request_id != request_id:
            continue
        events.append(redact_sensitive_data(asdict(event)))
    return events


def _retrieve_rag_references(real_agent: Any, query: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if not re.search(r"\b(risk|alert|device|guideline|investigation|evidence|policy|explain|reference|shared)\b", query, re.IGNORECASE):
        return [], {"status": "not_requested", "returned_count": 0, "references": [], "error": None}
    try:
        registry = getattr(real_agent, "planner", None)
        source_registry = getattr(registry, "knowledge_source_registry", None)
        rag_source = source_registry.get("rag")
        retrieved = rag_source.retrieve(query, k=3)
        diagnostics = getattr(rag_source, "last_retrieval_diagnostics", {})
    except Exception as exc:
        safe_error = type(exc).__name__
        return [], {
            "status": "error",
            "returned_count": 0,
            "references": [],
            "error": safe_error,
        }

    references = []
    for result in retrieved:
        if not isinstance(result, dict):
            continue
        excerpt = result.get("document") or result.get("content")
        references.append(redact_sensitive_data({
            "source": result.get("source") or result.get("document_name"),
            "document_name": result.get("document_name") or result.get("title") or result.get("document_title"),
            "section_title": result.get("section_title") or result.get("title"),
            "chunk_index": result.get("chunk_index"),
            "score": result.get("score"),
            "excerpt": str(excerpt).strip() if isinstance(excerpt, str) else None,
        }))
    status = "retrieved" if references else "no_results"
    return references, {
        "status": status,
        "returned_count": len(references),
        "references": references,
        "candidate_count": diagnostics.get("candidate_count", len(references)),
        "filtered_count": diagnostics.get("filtered_count", 0),
        "relevance_filter_removed_results": diagnostics.get("relevance_filter_removed_results", False),
        "error": None,
    }


def _extract_rag_references(output: Any) -> list[dict[str, Any]]:
    if not isinstance(output, dict):
        return []
    references = []
    for result in output.get("results") or []:
        if not isinstance(result, dict):
            continue
        references.append(redact_sensitive_data({
            "source": result.get("source"),
            "document_name": result.get("document_name") or result.get("title") or result.get("document_title"),
            "section_title": result.get("section_title") or result.get("title"),
            "chunk_index": result.get("chunk_index"),
            "score": result.get("score"),
        }))
    return references


def _rag_contract_from_observations(observations: list[Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    references: list[dict[str, Any]] = []
    status = "not_requested"
    retrieval_error = None
    diagnostics: dict[str, Any] = {}
    found_retrieval = False

    for observation in observations:
        metadata = getattr(observation, "metadata", {}) or {}
        output = getattr(observation, "output", None)
        if not isinstance(metadata, dict) or metadata.get("capability") != "retrieval":
            continue
        if not isinstance(output, dict) or "results" not in output:
            if not getattr(observation, "success", False):
                found_retrieval = True
                status = "error"
                retrieval_error = "Policy reference retrieval failed."
            continue

        found_retrieval = True
        results = output.get("results")
        for result in results if isinstance(results, list) else []:
            if not isinstance(result, dict):
                continue
            excerpt = result.get("document") or result.get("content")
            references.append(redact_sensitive_data({
                "source": result.get("source") or result.get("document_name"),
                "document_name": result.get("document_name") or result.get("title") or result.get("document_title"),
                "section_title": result.get("section_title") or result.get("title"),
                "chunk_index": result.get("chunk_index"),
                "score": result.get("score"),
                "excerpt": str(excerpt).strip() if isinstance(excerpt, str) else None,
            }))
        raw_diagnostics = output.get("diagnostics")
        diagnostics.update({
            key: value
            for key, value in (raw_diagnostics.items() if isinstance(raw_diagnostics, dict) else [])
            if key in {
                "candidate_count",
                "filtered_count",
                "relevance_filter_removed_results",
            }
        })
        status = "retrieved" if references else "no_results"

    if not found_retrieval:
        return [], {
            "status": "not_requested",
            "returned_count": 0,
            "references": [],
            "error": None,
        }
    return references, {
        "status": status,
        "returned_count": len(references),
        "references": references,
        **diagnostics,
        "error": retrieval_error if status == "error" else None,
    }


def _serialize_agent_observations(observations: list[Any]) -> list[dict[str, Any]]:
    serialized = []
    for item in observations:
        observation = (
            asdict(item) if hasattr(item, "__dataclass_fields__") else item
        )
        if isinstance(observation, dict) and observation.get("success") is False:
            metadata = observation.get("metadata")
            category = (
                metadata.get("failure_category")
                if isinstance(metadata, dict)
                else None
            )
            observation = {
                **observation,
                "error": _FAILURE_MESSAGES.get(
                    category,
                    "A processing step could not be completed.",
                ),
            }
        serialized.append(redact_sensitive_data(observation))
    return serialized


@app.post("/api/v1/fraud/investigate", response_model=FraudInvestigationResponse)
def investigate_fraud(
    payload: FraudInvestigationRequest,
    principal: AuthenticatedPrincipal = Depends(get_investigator_principal),
):
    request_id = str(uuid.uuid4())
    session_id = payload.session_id or str(uuid.uuid4())
    execution_session_id = _principal_session_id(session_id, principal)
    actor = principal.actor_id
    customer_ids = _extract_customer_ids(payload.query, payload.customer_id)
    unsupported_ids = extract_unsupported_identifiers(payload.query, payload.customer_id)
    _require_support_query_access(
        principal,
        payload.query,
        request_id=request_id,
        session_id=execution_session_id or session_id,
        endpoint="fraud_investigate",
    )
    principal.require_customer_access(customer_ids)
    session_key = (execution_session_id or session_id, actor)
    previous_turn = _session_customer_ids.get(session_key)
    conversation_context = (
        ConversationContext(customer_id=previous_turn[0], reliable=True)
        if not customer_ids and previous_turn is not None
        else None
    )
    try:
        classification = classify_query(
            payload.query,
            actor,
            context=conversation_context,
        )
    except Exception:
        logger.exception(
            "api.fraud.classification_error",
            extra={"request_id": request_id, "session_id": session_id},
        )
        failure = _failure_contract(
            request_id,
            "internal_error",
            "The request could not be classified. Please try again.",
            False,
        )
        emit_audit(make_event(
            "request_completed",
            request_id=request_id,
            session_id=session_id,
            status="failed",
            metadata={"endpoint": "fraud_investigate", "failure_category": "internal_error"},
        ))
        return FraudInvestigationResponse(
            request_id=request_id,
            session_id=session_id,
            user_id=actor,
            success=False,
            error=failure["message"],
            failure=failure,
            trace=_serialize_trace(request_id),
            metadata={"failure_category": "internal_error", "retryable": False},
        )
    is_explicit_follow_up = bool(
        not customer_ids
        and previous_turn is not None
        and (
            interpret_follow_up(
                payload.query,
                [{"query": previous_turn[1], "response": ""}],
            ) is not None
            or (
                classification.customer_id == previous_turn[0]
                and classification.category
                in {
                    QueryCategory.CUSTOMER_EVIDENCE,
                    QueryCategory.CUSTOMER_INVESTIGATION,
                }
            )
        )
    )
    if is_explicit_follow_up and previous_turn is not None:
        principal.require_customer_access([previous_turn[0]])
    customer_id = customer_ids[0] if customer_ids else None
    has_investigation_intent = bool(re.search(
        r"\b(investigat(?:e|ion|ing)|suspicious|customer|compare)\b",
        payload.query,
        re.IGNORECASE,
    ))
    is_reference_question = bool(
        re.search(
            r"^\s*(?:what|how|why|explain|describe|define)\b",
            payload.query,
            re.IGNORECASE,
        )
        and re.search(
            r"\b(?:fraud|investigat\w*|policy|guidelines?|alert|device|"
            r"evidence|shared|transaction|velocity|risk)\b",
            payload.query,
            re.IGNORECASE,
        )
    )
    if not customer_ids and unsupported_ids and has_investigation_intent:
        message = (
            "The request contains identifier(s) that are not supported customer IDs: "
            + ", ".join(unsupported_ids)
            + ". Customer IDs must use the C#### format; account, transaction, alert, "
            "device, and other identifiers are not treated as customer IDs."
        )
        emit_audit(make_event("request_completed", request_id=request_id, session_id=session_id, status="failed", metadata={"endpoint": "fraud_investigate", "failure_category": "unsupported_identifier"}))
        return FraudInvestigationResponse(
            request_id=request_id,
            session_id=session_id,
            user_id=actor,
            success=False,
            error=message,
            failure=_failure_contract(request_id, "unsupported_identifier", message, False),
            trace=_serialize_trace(request_id),
            metadata={
                "failure_category": "unsupported_identifier",
                "unsupported_identifiers": unsupported_ids,
                "authoritative": True,
                "retryable": False,
            },
        )

    if (
        classification.category
        in {
            QueryCategory.UNSUPPORTED_QUERY,
            QueryCategory.CLARIFICATION_REQUIRED,
        }
        or classification.action is QueryAction.CLARIFY
    ):
        failure_category = (
            "unsupported_query"
            if classification.action is QueryAction.REJECT
            or classification.category is QueryCategory.UNSUPPORTED_QUERY
            else "clarification_required"
        )
        if failure_category == "unsupported_query":
            is_support = (
                principal.actor_id in {"support", "support_user"}
                or "fraud:support" in principal.security_context.roles
            )
            if is_support:
                message = (
                    "Customer-specific fraud investigations are not available to Support."
                    if classification.intent in {
                        "customer_investigation",
                        "customer_evidence",
                        "fraud_analysis",
                    }
                    else "Support access is limited to approved fraud policies and investigation procedures. General knowledge and customer-specific fraud investigations are outside this scope."
                )
            else:
                message = (
                    "This interface supports fraud investigations, customer "
                    "activity and suspicious transaction analysis, alerts and "
                    "connected-entity evidence, risk assessments, and fraud "
                    "investigation policies."
                )
        elif classification.intent in {"customer_investigation", "customer_evidence"}:
            failure_category = "missing_customer"
            message = "A customer ID is required for this investigation request."
        else:
            message = "Please clarify the fraud-related request or provide a supported customer ID."
        emit_audit(make_event(
            "request_completed",
            request_id=request_id,
            session_id=session_id,
            status="expected",
            metadata={
                "endpoint": "fraud_investigate",
                "failure_category": failure_category,
                "actor_id": actor,
                "sanitized_summary": message,
                "query_category": classification.category.value,
                "query_intent": classification.intent,
            },
        ))
        return FraudInvestigationResponse(
            request_id=request_id,
            session_id=session_id,
            user_id=actor,
            success=False,
            error=message,
            failure=_failure_contract(
                request_id,
                failure_category,
                message,
                failure_category in {"clarification_required", "missing_customer"},
            ),
            trace=_serialize_trace(request_id),
            metadata={
                "failure_category": failure_category,
                "query_category": classification.category.value,
                "intent": classification.intent,
                "authoritative": True,
                "retryable": failure_category in {"clarification_required", "missing_customer"},
            },
        )

    emit_audit(make_event(
        "request_started",
        request_id=request_id,
        session_id=session_id,
        status="started",
        metadata={"endpoint": "fraud_investigate"},
    ))
    try:
        real_agent = get_real_agent()
    except Exception as exc:
        logger.exception(
            "api.fraud.composition_error",
            extra={"request_id": request_id, "session_id": session_id},
        )
        category = getattr(exc, "code", None)
        if not isinstance(category, str) or category not in _FAILURE_MESSAGES:
            category = "configuration"
        message = _FAILURE_MESSAGES[category]
        retryable = _retryable_for_failure(category)
        emit_audit(make_event("request_completed", request_id=request_id, session_id=session_id, status="failed", metadata={"endpoint": "fraud_investigate", "failure_category": category}))
        return FraudInvestigationResponse(
            request_id=request_id,
            session_id=session_id,
            user_id=actor,
            success=False,
            error=message,
            failure=_failure_contract(request_id, category, message, retryable),
            trace=_serialize_trace(request_id),
            metadata={"failure_category": category, "authoritative": True, "retryable": retryable},
        )
    if (
        not customer_ids
        and has_investigation_intent
        and not is_explicit_follow_up
        and not is_reference_question
    ):
        emit_audit(make_event("request_completed", request_id=request_id, session_id=session_id, status="failed", metadata={"endpoint": "fraud_investigate", "failure_category": "missing_customer"}))
        return FraudInvestigationResponse(
            request_id=request_id,
            session_id=session_id,
            user_id=actor,
            success=False,
            error="A customer ID is required for this investigation request.",
            failure=_failure_contract(
                request_id,
                "missing_customer",
                "A customer ID is required for this investigation request.",
                True,
            ),
            trace=_serialize_trace(request_id),
            metadata={"failure_category": "missing_customer", "authoritative": True, "retryable": True},
        )
    try:
        workflow = real_agent.workflow_registry.get("fraud_investigation")
        planner = getattr(workflow, "plan_query", None)
    except Exception:
        logger.exception(
            "api.fraud.workflow_lookup_error",
            extra={"request_id": request_id, "session_id": session_id},
        )
        category = "workflow_contract"
        message = _FAILURE_MESSAGES[category]
        emit_audit(make_event(
            "request_completed",
            request_id=request_id,
            session_id=session_id,
            status="failed",
            metadata={"endpoint": "fraud_investigate", "failure_category": category},
        ))
        return FraudInvestigationResponse(
            request_id=request_id,
            session_id=session_id,
            user_id=actor,
            success=False,
            error=message,
            failure=_failure_contract(request_id, category, message, False),
            trace=_serialize_trace(request_id),
            metadata={"failure_category": category, "retryable": False},
        )
    try:
        planned = (
            planner(payload.query, customer_id=payload.customer_id)
            if callable(planner)
            else Task(
                id="task-1",
                description="Run the explicitly requested investigation",
                input={
                    "workflow": "fraud_investigation",
                    "query": payload.query,
                    "query_kind": "investigation",
                    "customer_id": customer_id,
                    "customer_ids": customer_ids,
                    "unsupported_entities": unsupported_ids,
                },
                metadata={"capability": "workflow", "workflow": "fraud_investigation"},
            )
            if customer_ids and re.search(
                r"\b(?:investigat(?:e|ion|ing)|suspicious activity|fraud assessment|risk assessment)\b",
                payload.query,
                re.IGNORECASE,
            )
            else None
        )
    except Exception:
        logger.exception(
            "api.fraud.planning_error",
            extra={"request_id": request_id, "session_id": session_id},
        )
        category = "planning_failed"
        message = _FAILURE_MESSAGES[category]
        emit_audit(make_event(
            "request_completed",
            request_id=request_id,
            session_id=session_id,
            status="failed",
            metadata={"endpoint": "fraud_investigate", "failure_category": category},
        ))
        return FraudInvestigationResponse(
            request_id=request_id,
            session_id=session_id,
            user_id=actor,
            success=False,
            error=message,
            failure=_failure_contract(request_id, category, message, False),
            trace=_serialize_trace(request_id),
            metadata={"failure_category": category, "retryable": False},
        )
    tasks = (
        planned.tasks
        if isinstance(planned, Plan)
        else [planned]
        if isinstance(planned, Task)
        else []
    )
    workflow_task = next(
        (
            task for task in tasks
            if task.metadata.get("capability") == "workflow"
        ),
        None,
    )
    planned_kind = (
        workflow_task.input.get("query_kind")
        if workflow_task is not None
        else None
    )

    # The API stores only the most recent explicit customer request. Reuse it
    # only when the new query is recognized as an explicit follow-up.
    if (
        is_explicit_follow_up
        and previous_turn is not None
        and classification.category
        in {
            QueryCategory.CUSTOMER_EVIDENCE,
            QueryCategory.CUSTOMER_INVESTIGATION,
        }
        and (workflow_task is None or planned_kind == "clarification_required")
    ):
        customer_ids = [previous_turn[0]]
        customer_id = previous_turn[0]
        try:
            planned = planner(payload.query, customer_id=customer_id)
        except Exception:
            logger.exception(
                "api.fraud.follow_up_planning_error",
                extra={"request_id": request_id, "session_id": session_id},
            )
            category = "planning_failed"
            message = _FAILURE_MESSAGES[category]
            emit_audit(make_event(
                "request_completed",
                request_id=request_id,
                session_id=session_id,
                status="failed",
                metadata={"endpoint": "fraud_investigate", "failure_category": category},
            ))
            return FraudInvestigationResponse(
                request_id=request_id,
                session_id=session_id,
                user_id=actor,
                success=False,
                error=message,
                failure=_failure_contract(request_id, category, message, False),
                trace=_serialize_trace(request_id),
                metadata={"failure_category": category, "retryable": False},
            )
        tasks = (
            planned.tasks
            if isinstance(planned, Plan)
            else [planned]
            if isinstance(planned, Task)
            else []
        )
        workflow_task = next(
            (task for task in tasks if task.metadata.get("capability") == "workflow"),
            None,
        )
        planned_kind = (
            workflow_task.input.get("query_kind")
            if workflow_task is not None
            else None
        )

    has_retrieval_task = any(
        task.metadata.get("capability") == "retrieval"
        for task in tasks
    )
    if planned_kind == "unsupported_identifier" or (
        not customer_ids and unsupported_ids and planned_kind is not None
    ):
        message = (
            "The request contains identifier(s) that are not supported customer IDs: "
            + ", ".join(unsupported_ids)
            + ". Customer IDs must use the C#### format; account, transaction, alert, "
            "device, and other identifiers are not treated as customer IDs."
        )
        emit_audit(make_event("request_completed", request_id=request_id, session_id=session_id, status="failed", metadata={"endpoint": "fraud_investigate", "failure_category": "unsupported_identifier"}))
        return FraudInvestigationResponse(
            request_id=request_id,
            session_id=session_id,
            user_id=actor,
            success=False,
            error=message,
            failure=_failure_contract(request_id, "unsupported_identifier", message, False),
            trace=_serialize_trace(request_id),
            metadata={
                "failure_category": "unsupported_identifier",
                "unsupported_identifiers": unsupported_ids,
                "authoritative": True,
                "retryable": False,
            },
        )

    if planned_kind == "clarification_required":
        emit_audit(make_event("request_completed", request_id=request_id, session_id=session_id, status="failed", metadata={"endpoint": "fraud_investigate", "failure_category": "clarification_required"}))
        return FraudInvestigationResponse(
            request_id=request_id,
            session_id=session_id,
            user_id=actor,
            success=False,
            error="Please provide a supported customer ID in the C#### format so I can answer this customer-specific request.",
            failure=_failure_contract(
                request_id,
                "clarification_required",
                "Please provide a supported customer ID in the C#### format so I can answer this customer-specific request.",
                True,
            ),
            trace=_serialize_trace(request_id),
            metadata={
                "failure_category": "clarification_required",
                "intent": "clarification_required",
                "authoritative": True,
                "retryable": True,
            },
        )

    if customer_ids and planned_kind is None and not has_retrieval_task:
        emit_audit(make_event("request_completed", request_id=request_id, session_id=session_id, status="failed", metadata={"endpoint": "fraud_investigate", "failure_category": "clarification_required"}))
        return FraudInvestigationResponse(
            request_id=request_id,
            session_id=session_id,
            user_id=actor,
            success=False,
            error="Please clarify whether you want a full investigation or a specific customer data query.",
            failure=_failure_contract(
                request_id,
                "clarification_required",
                "Please clarify whether you want a full investigation or a specific customer data query.",
                True,
            ),
            trace=_serialize_trace(request_id),
            metadata={
                "failure_category": "clarification_required",
                "intent": "clarification_required",
                "authoritative": True,
                "retryable": True,
            },
        )

    # Mixed operational/reference plans and policy-only tasks already flow
    # through Agent planning, authorization, retrieval, and synthesis.
    requires_synthesis = bool(
        planned_kind
        in {
            "transactions",
            "alerts",
            "accounts",
            "connections",
            "device_count",
            "risk_assessment",
            "timeline",
            "alert_transactions",
            "correlated_analysis",
            "comparison",
        }
        or re.search(r"\bwhy\b.*\brisk\b", payload.query, re.IGNORECASE)
    )
    if has_retrieval_task or requires_synthesis:
        response = _run_agent_as_principal(
            real_agent,
            payload.query,
            session_id=execution_session_id or session_id,
            request_id=request_id,
            principal=principal,
        )
        observations = response.trace or []
        rag_references, rag_retrieval = _rag_contract_from_observations(observations)
        structured_results = [
            getattr(observation, "output", None)
            for observation in observations
            if getattr(observation, "success", False)
            and callable(
                getattr(getattr(observation, "output", None), "as_dict", None)
            )
            and (
                hasattr(getattr(observation, "output", None), "query_label")
                or hasattr(getattr(observation, "output", None), "outcome")
            )
        ]
        structured_result = (
            structured_results[-1] if structured_results else None
        )
        structured_payload = (
            structured_result.as_dict()
            if structured_result is not None
            else None
        )
        investigation_results = [
            getattr(observation, "output", None)
            for observation in observations
            if isinstance(getattr(observation, "output", None), InvestigationResult)
        ]
        response_success = response.success
        response_error = response.error
        request_partial = (
            bool(unsupported_ids)
            or getattr(structured_result, "outcome", None) == "partial"
        )
        if (
            planned_kind
            in {
                "transactions",
                "alerts",
                "accounts",
                "connections",
                "device_count",
                "risk_assessment",
                "timeline",
                "alert_transactions",
                "correlated_analysis",
                "comparison",
            }
            and response.success
            and structured_result is None
            and not investigation_results
        ):
            logger.error(
                "api.fraud.workflow_result_missing",
                extra={"request_id": request_id, "intent": planned_kind},
            )
            response_success = False
            response_error = (
                "The fraud workflow completed without a structured result."
            )
        reports = investigation_results
        investigation_payload = (
            _build_investigation_payload(
                reports[0],
                request_id,
                rag_references,
                _serialize_agent_observations(observations),
            )
            if reports and planned_kind != "risk_assessment"
            else None
        )
        if (
            workflow_task is not None
            and customer_id
            and (structured_result is not None or reports)
        ):
            _session_customer_ids[session_key] = (customer_id, payload.query)
        intent = (
            "combined_investigation_policy"
            if has_retrieval_task and workflow_task is not None
            else "policy_query"
            if has_retrieval_task
            else planned_kind
            if planned_kind
            in {
                "transactions",
                "alerts",
                "accounts",
                "connections",
                "device_count",
                "risk_assessment",
                "timeline",
                "alert_transactions",
                "correlated_analysis",
                "comparison",
            }
            else "risk_explanation"
        )
        request_status = (
            "partial"
            if request_partial
            else "completed"
            if response_success
            else "failed"
        )
        rag_references_safe = response_success and not request_partial
        agent_failure_category = (
            response.metadata.get("failure_category")
            if isinstance(response.metadata, dict)
            else None
        )
        response_error_metadata = (
            response.metadata.get("response_error", {})
            if isinstance(response.metadata, dict)
            else {}
        )
        response_error_code = (
            response_error_metadata.get("code")
            if isinstance(response_error_metadata, dict)
            else None
        )
        if not isinstance(agent_failure_category, str):
            agent_failure_category = (
                "authorization"
                if isinstance(response.metadata, dict)
                and response.metadata.get("authorization_denied") is True
                else "workflow_contract"
                if response_error == "The fraud workflow completed without a structured result."
                else "context_window_exceeded"
                if response_error_code == "context_window_exceeded"
                else response_error_code
                if isinstance(response_error_code, str) and response_error_code in _FAILURE_MESSAGES
                else "response_generation_failed"
                if isinstance(response_error_code, str)
                else "internal_error"
            )
        failure = (
            _failure_contract(
                request_id,
                agent_failure_category,
                response_error or "",
                _retryable_for_failure(
                    agent_failure_category,
                    response.metadata if isinstance(response.metadata, dict) else None,
                ),
            )
            if not response_success and not request_partial
            else None
        )
        if failure is not None:
            response_success = False
        safe_response_metadata = dict(response.metadata or {})
        safe_response_metadata.pop("response_error", None)
        emit_audit(make_event(
            "request_completed",
            request_id=request_id,
            session_id=session_id,
            status=request_status,
            metadata={
                "endpoint": "fraud_investigate",
                "intent": intent,
                **(
                    {"failure_category": agent_failure_category}
                    if failure is not None
                    else {}
                ),
            },
        ))
        return FraudInvestigationResponse(
            request_id=request_id,
            session_id=session_id,
            user_id=actor,
            success=response_success and not request_partial,
            output=redact_sensitive_data(response.output),
            investigation=investigation_payload,
            metadata={
                **redact_sensitive_data(safe_response_metadata),
                "intent": intent,
                "selected_mode": "agent",
                "request_status": request_status,
                **(
                    {
                        "failure_category": agent_failure_category,
                        "retryable": failure["retryable"],
                    }
                    if failure is not None
                    else {}
                ),
                "rag_references_safe": rag_references_safe,
                **(
                    {"structured_result": redact_sensitive_data(structured_payload)}
                    if structured_payload is not None
                    else {}
                ),
                **(
                    {"unsupported_identifiers": unsupported_ids}
                    if unsupported_ids
                    else {}
                ),
            },
            rag_references=rag_references if rag_references_safe else [],
            rag_retrieval={
                **rag_retrieval,
                "references": (
                    rag_retrieval["references"] if rag_references_safe else []
                ),
                "returned_count": (
                    rag_retrieval["returned_count"] if rag_references_safe else 0
                ),
            },
            trace=_serialize_agent_observations(observations),
            error=(
                "The request was partially fulfilled; unsupported or unresolved identifiers are listed in metadata or the structured result."
                if request_partial
                else failure["message"]
                if failure is not None
                else redact_sensitive_data(response_error)
            ),
            failure=failure,
        )

    if len(customer_ids) > 1:
        rag_references = []
        rag_retrieval = {
            "status": "not_requested",
            "returned_count": 0,
            "references": [],
            "error": None,
        }
        context = AgentContext(
            request_id=request_id,
            session_id=execution_session_id or session_id,
            user_id=actor,
            security_context=principal.security_context,
        )
        try:
            aggregate_result = workflow.execute(
                dict(workflow_task.input),
                context,
            )
        except PermissionError as exc:
            emit_audit(make_event("request_completed", request_id=request_id, session_id=session_id, status="failed", metadata={"endpoint": "fraud_investigate", "failure_category": "authorization"}))
            message = _FAILURE_MESSAGES["authorization"]
            return FraudInvestigationResponse(request_id=request_id, session_id=session_id, user_id=actor, success=False, error=message, failure=_failure_contract(request_id, "authorization", message, False), trace=_serialize_trace(request_id), metadata={"failure_category": "authorization", "authoritative": True, "retryable": False})
        except WorkflowExecutionError as exc:
            category = exc.failure_category or "infrastructure"
            message = _failure_contract(
                request_id,
                category,
                str(exc),
                exc.retryable,
            )["message"]
            emit_audit(make_event("request_completed", request_id=request_id, session_id=session_id, status="failed", metadata={"endpoint": "fraud_investigate", "failure_category": category}))
            return FraudInvestigationResponse(request_id=request_id, session_id=session_id, user_id=actor, success=False, error=message, failure=_failure_contract(request_id, category, message, exc.retryable), trace=_serialize_trace(request_id), metadata={"failure_category": category, "authoritative": exc.authoritative, "retryable": exc.retryable})
        if not isinstance(aggregate_result, FraudAggregateInvestigationResult):
            logger.error(
                "api.fraud.aggregate_contract_mismatch",
                extra={"request_id": request_id, "result_type": type(aggregate_result).__name__},
            )
            emit_audit(make_event("request_completed", request_id=request_id, session_id=session_id, status="failed", metadata={"endpoint": "fraud_investigate", "failure_category": "workflow_contract"}))
            return FraudInvestigationResponse(
                request_id=request_id,
                session_id=session_id,
                user_id=actor,
                success=False,
                error="The fraud workflow returned an invalid aggregate investigation result.",
                failure=_failure_contract(
                    request_id,
                    "workflow_contract",
                    "The fraud workflow returned an invalid aggregate investigation result.",
                    False,
                ),
                trace=_serialize_trace(request_id),
                metadata={"failure_category": "workflow_contract", "authoritative": True, "retryable": False},
            )
        trace_entries = _serialize_trace(request_id)
        entity_results = [
            _build_investigation_payload(item, request_id, rag_references, trace_entries)
            for item in aggregate_result.results
        ]
        outcome = aggregate_result.outcome
        narrative = aggregate_result.to_narrative()
        aggregate = {
            "outcome": outcome,
            "original_query": payload.query,
            "requested_entities": aggregate_result.requested_entities,
            "resolved_entities": aggregate_result.resolved_entities,
            "unresolved_entities": aggregate_result.unresolved_entities,
            "unsupported_entities": unsupported_ids,
            "entity_results": entity_results,
            "narrative": narrative,
        }
        status = "partial" if outcome == "partial" else "completed"
        emit_audit(make_event("request_completed", request_id=request_id, session_id=session_id, status=status, metadata={"endpoint": "fraud_investigate", "customer_ids": customer_ids, "unresolved_entities": aggregate_result.unresolved_entities}))
        trace_entries = _serialize_trace(request_id)
        return FraudInvestigationResponse(
            request_id=request_id,
            session_id=session_id,
            user_id=actor,
            success=outcome == "complete",
            aggregate_investigation=aggregate,
            rag_references=rag_references,
            rag_retrieval=rag_retrieval,
            trace=trace_entries,
            error=("One or more requested entities were unresolved, unsupported, or had incomplete evidence." if outcome == "partial" else None),
            metadata={"workflow": "fraud_investigation", "selected_mode": "workflow", "status": outcome, "requested_entities": aggregate_result.requested_entities, "resolved_entities": aggregate_result.resolved_entities, "unresolved_entities": aggregate_result.unresolved_entities, "unsupported_identifiers": unsupported_ids, "authoritative": True},
        )

    if customer_id:
        _session_customer_ids[session_key] = (customer_id, payload.query)
        context = AgentContext(
            request_id=request_id,
            session_id=execution_session_id or session_id,
            user_id=actor,
            security_context=principal.security_context,
        )
        try:
            result = workflow.execute(
                {
                    **workflow_task.input,
                    "workflow": "fraud_investigation",
                    "query": payload.query,
                    "query_kind": planned_kind,
                    "customer_id": customer_id,
                    "customer_ids": customer_ids,
                    "unsupported_entities": unsupported_ids,
                },
                context,
            )
        except PermissionError as exc:
            emit_audit(make_event("request_completed", request_id=request_id, session_id=session_id, status="failed", metadata={"endpoint": "fraud_investigate", "failure_category": "authorization"}))
            message = _FAILURE_MESSAGES["authorization"]
            return FraudInvestigationResponse(request_id=request_id, session_id=session_id, user_id=actor, success=False, error=message, failure=_failure_contract(request_id, "authorization", message, False), trace=_serialize_trace(request_id), metadata={"failure_category": "authorization", "authoritative": True, "retryable": False})
        except WorkflowExecutionError as exc:
            category = exc.failure_category or "infrastructure"
            message = _failure_contract(
                request_id,
                category,
                str(exc),
                exc.retryable,
            )["message"]
            emit_audit(make_event("request_completed", request_id=request_id, session_id=session_id, status="failed", metadata={"endpoint": "fraud_investigate", "failure_category": category}))
            return FraudInvestigationResponse(request_id=request_id, session_id=session_id, user_id=actor, success=False, error=message, failure=_failure_contract(request_id, category, message, exc.retryable), trace=_serialize_trace(request_id), metadata={"failure_category": category, "authoritative": exc.authoritative, "retryable": exc.retryable})
        except Exception:
            logger.exception("api.fraud.unhandled_error", extra={"request_id": request_id, "session_id": session_id})
            emit_audit(make_event("request_completed", request_id=request_id, session_id=session_id, status="failed", metadata={"endpoint": "fraud_investigate", "failure_category": "infrastructure"}))
            message = _FAILURE_MESSAGES["infrastructure"]
            return FraudInvestigationResponse(request_id=request_id, session_id=session_id, user_id=actor, success=False, error=message, failure=_failure_contract(request_id, "infrastructure", message, False), trace=_serialize_trace(request_id), metadata={"failure_category": "infrastructure", "authoritative": True, "retryable": False})

        rag_references = []
        rag_retrieval = {
            "status": "not_requested",
            "returned_count": 0,
            "references": [],
            "error": None,
        }
        request_status = (
            "partial"
            if result.status == "partial" or unsupported_ids
            else "completed"
        )
        error_parts = []
        if result.status == "partial":
            error_parts.append(
                "Investigation is partial; required Neo4j graph evidence is "
                f"unavailable for: {', '.join(result.unavailable_resources)}. "
                "No final risk classification was produced."
            )
        if unsupported_ids:
            error_parts.append(
                "The following identifiers could not be investigated because "
                "only customer IDs in the C#### format are supported: "
                + ", ".join(unsupported_ids)
                + "."
            )
        emit_audit(make_event(
            "request_completed",
            request_id=request_id,
            session_id=session_id,
            status=request_status,
            metadata={
                "endpoint": "fraud_investigate",
                "customer_id": customer_id,
                "unsupported_identifiers": unsupported_ids,
            },
        ))
        trace = _serialize_trace(request_id)
        investigation = _build_investigation_payload(
            result,
            request_id,
            rag_references,
            trace,
        )
        metadata = {
            "workflow": "fraud_investigation",
            "selected_mode": "workflow",
            "status": result.status,
            "investigation_status": result.status,
            "request_status": request_status,
            "unsupported_identifiers": unsupported_ids,
            "authoritative": True,
        }
        if result.status == "partial":
            metadata["evidence_availability"] = result.evidence_availability
            metadata["retryable"] = True
        return FraudInvestigationResponse(
            request_id=request_id,
            session_id=session_id,
            user_id=actor,
            success=request_status == "completed",
            investigation=investigation,
            rag_references=rag_references,
            rag_retrieval=rag_retrieval,
            error=" ".join(error_parts) or None,
            trace=trace,
            metadata=metadata,
        )

    response = _run_agent_as_principal(
        real_agent,
        payload.query,
        session_id=execution_session_id or session_id,
        request_id=request_id,
        principal=principal,
    )
    trace = _serialize_agent_observations(response.trace or [])
    rag_references, rag_retrieval = _rag_contract_from_observations(response.trace or [])
    metadata = dict(response.metadata or {})
    response_error_metadata = metadata.get("response_error", {})
    response_error_code = (
        response_error_metadata.get("code")
        if isinstance(response_error_metadata, dict)
        else None
    )
    failure_category = metadata.get("failure_category")
    if not isinstance(failure_category, str):
        failure_category = (
            "authorization"
            if metadata.get("authorization_denied") is True
            else "context_window_exceeded"
            if response_error_code == "context_window_exceeded"
            else response_error_code
            if isinstance(response_error_code, str) and response_error_code in _FAILURE_MESSAGES
            else "response_generation_failed"
            if isinstance(response_error_code, str)
            else "retrieval_failed"
            if rag_retrieval["status"] == "error"
            else "internal_error"
        )
    failure = (
        _failure_contract(
            request_id,
            failure_category,
            str(response.error or ""),
            _retryable_for_failure(failure_category, metadata),
        )
        if not response.success
        else None
    )
    if failure is not None:
        metadata["failure_category"] = failure_category
        metadata["retryable"] = failure["retryable"]
    metadata["rag_references_safe"] = response.success
    metadata.pop("response_error", None)
    emit_audit(make_event(
        "request_completed",
        request_id=request_id,
        session_id=session_id,
        status="completed" if response.success else "failed",
        metadata={
            "endpoint": "fraud_investigate",
            **(
                {"failure_category": failure_category}
                if failure is not None
                else {}
            ),
        },
    ))
    return FraudInvestigationResponse(
        request_id=request_id,
        session_id=session_id,
        user_id=metadata.get("user_id") or actor,
        success=response.success,
        output=redact_sensitive_data(response.output),
        rag_references=rag_references if response.success else [],
        rag_retrieval={
            **rag_retrieval,
            "references": rag_retrieval["references"] if response.success else [],
            "returned_count": rag_retrieval["returned_count"] if response.success else 0,
        },
        trace=trace,
        error=failure["message"] if failure is not None else None,
        failure=failure,
        metadata=redact_sensitive_data(metadata),
    )


@app.get("/api/v1/dashboard/overview", response_model=DashboardOverviewResponse)
def dashboard_overview(
    principal: AuthenticatedPrincipal = Depends(get_authenticated_principal),
):
    """Return bounded SQLite aggregates and independently verified source status."""
    principal.require_actor("investigator")
    principal.require_scope("fraud:dashboard:read")
    data: dict[str, Any] = {}
    sqlite_status = DashboardSourceStatus(
        state="unavailable",
        detail="Fraud SQLite data is unavailable or not initialized.",
    )
    try:
        config = get_config()
        repository = SQLiteFraudRepository(
            fraud_database_path(config.sql_database_path)
        )
        data = repository.dashboard_overview()
        sqlite_status = DashboardSourceStatus(
            state="available",
            detail="Fraud SQLite database responded; metrics use read-only aggregates.",
        )
    except Exception as exc:
        logger.warning(
            "api.dashboard.sqlite_unavailable",
            extra={"failure_type": type(exc).__name__},
        )

    neo4j_status = DashboardSourceStatus(
        state="unknown",
        detail="Neo4j availability could not be independently verified.",
    )
    if sqlite_status.state != "unavailable":
        real_agent = None
        try:
            real_agent = get_real_agent()
            graph = real_agent.knowledge_graph_registry.get("customer_graph")
            with graph._session() as session:
                session.run("RETURN 1 AS ok").consume()
            neo4j_status = DashboardSourceStatus(
                state="available",
                detail="Neo4j customer graph responded to a read-only health check.",
            )
        except Exception as exc:
            logger.warning(
                "api.dashboard.neo4j_unverified",
                extra={"failure_type": type(exc).__name__},
            )
            if real_agent is not None:
                neo4j_status = DashboardSourceStatus(
                    state="unavailable",
                    detail="Neo4j customer graph did not respond to the health check.",
                )
    else:
        logger.info("api.dashboard.neo4j_not_checked", extra={"reason": "sqlite_unavailable"})

    if sqlite_status.state == "unavailable":
        service_status = DashboardSourceStatus(
            state="unavailable",
            detail="Investigation requires the initialized fraud SQLite database.",
        )
    elif neo4j_status.state == "available":
        service_status = DashboardSourceStatus(
            state="available",
            detail="SQLite and Neo4j are available for real investigations.",
        )
    elif neo4j_status.state == "unavailable":
        service_status = DashboardSourceStatus(
            state="degraded",
            detail="SQLite is available, but required Neo4j graph evidence is unavailable.",
        )
    else:
        service_status = DashboardSourceStatus(
            state="unknown",
            detail="SQLite is available; complete investigation readiness could not be verified.",
        )

    return DashboardOverviewResponse(
        metrics=DashboardMetrics(**data.get("metrics", {})),
        case_severity_distribution=data.get("case_severity_distribution"),
        activity=data.get("activity", []),
        recent_investigations=data.get("recent_investigations", []),
        priority_alerts=data.get("priority_alerts", []),
        data_sources={
            "sqlite": sqlite_status,
            "neo4j": neo4j_status,
            "investigation_service": service_status,
        },
    )


@app.get("/api/v1/status")
def system_status(
    _principal: AuthenticatedPrincipal = Depends(get_status_principal),
):
    config = load_config_from_env()
    components: dict[str, dict[str, str]] = {}

    components["fastapi"] = {"state": "available", "detail": "API process is responding"}
    components["model"] = {"state": "configured", "detail": config.model_provider}

    try:
        real_agent = get_real_agent()
    except Exception:
        real_agent = None

    if real_agent is None:
        components["sqlite"] = {"state": "unavailable", "detail": "Real fraud configuration is not available"}
        components["mysql"] = {"state": "unavailable", "detail": "Real fraud configuration is not available"}
        components["neo4j"] = {"state": "unavailable", "detail": "Real fraud configuration is not available"}
        components["rag"] = {"state": "unknown", "detail": "RAG status could not be determined"}
        return {"status": "ok", "components": components}

    try:
        sqlite_source = real_agent.execution_manager.knowledge_source_registry.get("business_db")
        sqlite_source.schema_metadata()
        components["sqlite"] = {"state": "available", "detail": "Read-only fraud source responded"}
    except Exception:
        components["sqlite"] = {"state": "unavailable", "detail": "Could not reach SQLite"}
    components["mysql"] = {
        **components["sqlite"],
        "detail": "Legacy status alias; use the SQLite component.",
    }

    try:
        graph = real_agent.knowledge_graph_registry.get("customer_graph")
        with graph._session() as session:
            session.run("RETURN 1 AS ok").consume()
        components["neo4j"] = {"state": "available", "detail": "Customer graph responded"}
    except Exception:
        components["neo4j"] = {"state": "unavailable", "detail": "Could not reach Neo4j"}

    try:
        rag_source = real_agent.planner.knowledge_source_registry.get("rag")
        documents = rag_source.pipeline.loader.load()
        components["rag"] = {"state": "available" if documents else "unavailable", "detail": f"{len(documents)} fraud reference document(s) configured"}
    except Exception:
        components["rag"] = {"state": "unknown", "detail": "RAG status could not be determined"}

    return {"status": "ok", "components": components}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/ready")
def ready():
    try:
        config = load_config_from_env()
        if config.model_provider not in SUPPORTED_MODEL_PROVIDERS:
            raise ValueError(f"Unsupported MODEL_PROVIDER: {config.model_provider}")
        return {"status": "ready", "model_provider": config.model_provider}
    except ValueError as exc:
        raise HTTPException(status_code=503, detail={"error": "configuration_error", "message": str(exc)}) from exc


@app.get("/api/v1/orchestrator/{request_id}/trace")
def get_orchestration_trace(
    request_id: str,
    principal: AuthenticatedPrincipal = Depends(get_investigator_principal),
):
    principal.require_actor("investigator")
    principal.require_scope("fraud:audit:read")
    events = []
    for event in get_events():
        payload = redact_sensitive_data(asdict(event))
        if event.request_id == request_id or event.orchestration_id == request_id:
            events.append(payload)
    return {"request_id": request_id, "events": events}
