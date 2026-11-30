import ast
from contextlib import asynccontextmanager
import json
import logging
import inspect
import re
from dataclasses import asdict
from functools import lru_cache
from typing import Any, Literal, Optional
import uuid

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from core.composition import create_agent
from core.orchestrator import Orchestrator
from core.audit_logger import get_events
from core.audit_logger import emit as emit_audit
from core.config import (
    SUPPORTED_MODEL_PROVIDERS,
    get_config,
    load_config_from_env,
)
from core.contracts.audit import make_event
from core.contracts.response import AgentResponse
from core.security.redaction import redact_sensitive_data
from core.contracts.execution import AgentContext
from core.contracts.workflow import WorkflowExecutionError
from apps.fraud.real import close_real_agent, create_real_agent
from apps.fraud.data.paths import fraud_database_path
from apps.fraud.data.sqlite_store import SQLiteFraudRepository
from apps.fraud.domain import FraudAggregateInvestigationResult
from apps.fraud.identifiers import (
    extract_customer_ids as find_customer_ids,
    extract_unsupported_identifiers,
)

logger = logging.getLogger(__name__)


class AgentRunRequest(BaseModel):
    query: str = Field(min_length=1)
    session_id: Optional[str] = None
    user_id: Optional[str] = None
    agent: Optional[str] = None
    workflow: Optional[str] = None
    delegations: Optional[list[dict[str, Any]]] = None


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


class FraudInvestigationRequest(BaseModel):
    query: str = Field(min_length=1)
    session_id: Optional[str] = None
    customer_id: Optional[str] = None
    user_id: Optional[str] = None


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


_session_customer_ids: dict[str, str] = {}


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


@asynccontextmanager
async def lifespan(_application):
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


app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


@app.post("/api/v1/agent/run", response_model=LegacyAgentRunResponse)
def run_agent(
    payload: AgentRunRequest,
    request: Request,
    agent=Depends(get_agent),
):
    logger.info(
        "api.agent.request",
        extra={
            "session_id": payload.session_id,
            "user_id": payload.user_id,
            "path": request.url.path,
        },
    )

    request_id = str(uuid.uuid4())
    emit_audit(make_event("request_started", request_id=request_id, session_id=payload.session_id, status="started", metadata={"endpoint": "agent"}))
    try:
        run_kwargs = {
            "session_id": payload.session_id,
            "user_id": payload.user_id,
        }
        if "request_id" in inspect.signature(agent.run).parameters:
            run_kwargs["request_id"] = request_id
        response = agent.run(payload.query, **run_kwargs)
    except Exception as exc:
        logger.exception(
            "api.agent.unhandled_error",
            extra={
                "session_id": payload.session_id,
                "user_id": payload.user_id,
            },
        )
        raise HTTPException(
            status_code=500,
            detail="Agent execution failed.",
        ) from exc

    serialized = _serialize_response(response)
    if serialized.request_id == "unknown":
        serialized.request_id = request_id
    emit_audit(make_event("request_completed", request_id=serialized.request_id, session_id=payload.session_id, status="completed" if serialized.success else "failed", metadata={"endpoint": "agent"}))
    return serialized


@app.post("/api/v1/orchestrator/run", response_model=AgentRunResponse)
def run_orchestrator(
    payload: AgentRunRequest,
    request: Request,
    orchestrator=Depends(get_orchestrator),
):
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
            session_id=payload.session_id,
            user_id=payload.user_id,
        )
    except Exception as exc:
        logger.exception("api.orchestrator.unhandled_error")
        raise HTTPException(status_code=500, detail="Orchestrator execution failed.") from exc

    serialized = _serialize_response(response)
    if serialized.request_id == "unknown":
        serialized.request_id = request_id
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


@app.post("/api/v1/fraud/investigate", response_model=FraudInvestigationResponse)
def investigate_fraud(payload: FraudInvestigationRequest):
    request_id = str(uuid.uuid4())
    session_id = payload.session_id or str(uuid.uuid4())
    actor = payload.user_id or "investigator"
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
        logger.exception("api.fraud.composition_error")
        emit_audit(make_event("request_completed", request_id=request_id, session_id=session_id, status="failed", metadata={"endpoint": "fraud_investigate", "failure_category": "configuration"}))
        return FraudInvestigationResponse(request_id=request_id, session_id=session_id, user_id=actor, success=False, error="Real fraud composition is unavailable. Initialize the SQLite fraud dataset and configure the Neo4j resources.", trace=_serialize_trace(request_id), metadata={"failure_category": "configuration", "authoritative": True, "retryable": False})
    customer_ids = _extract_customer_ids(payload.query, payload.customer_id)
    unsupported_ids = extract_unsupported_identifiers(payload.query, payload.customer_id)
    customer_id = customer_ids[0] if customer_ids else None
    if customer_id is None and payload.session_id:
        session_customer_id = _session_customer_ids.get(payload.session_id)
        if session_customer_id:
            customer_ids = [session_customer_id]
            customer_id = session_customer_id

    investigation_intent = re.search(
        r"\b(investigat(?:e|ion|ing)|suspicious|customer|compare)\b",
        payload.query,
        re.IGNORECASE,
    )
    if not customer_ids and unsupported_ids and investigation_intent:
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
            trace=_serialize_trace(request_id),
            metadata={
                "failure_category": "unsupported_identifier",
                "unsupported_identifiers": unsupported_ids,
                "authoritative": True,
            },
        )

    if len(customer_ids) > 1:
        rag_references, rag_retrieval = _retrieve_rag_references(real_agent, payload.query)
        workflow = real_agent.workflow_registry.get("fraud_investigation")
        context = AgentContext(request_id=request_id, session_id=session_id, user_id=actor)
        try:
            aggregate_result = workflow.execute(
                {
                    "workflow": "fraud_investigation",
                    "query": payload.query,
                    "query_kind": "investigation",
                    "customer_id": customer_id,
                    "customer_ids": customer_ids,
                    "unsupported_entities": unsupported_ids,
                },
                context,
            )
        except PermissionError as exc:
            emit_audit(make_event("request_completed", request_id=request_id, session_id=session_id, status="failed", metadata={"endpoint": "fraud_investigate", "failure_category": "authorization"}))
            return FraudInvestigationResponse(request_id=request_id, session_id=session_id, user_id=actor, success=False, error=str(exc), trace=_serialize_trace(request_id))
        except WorkflowExecutionError as exc:
            emit_audit(make_event("request_completed", request_id=request_id, session_id=session_id, status="failed", metadata={"endpoint": "fraud_investigate", "failure_category": exc.failure_category}))
            return FraudInvestigationResponse(request_id=request_id, session_id=session_id, user_id=actor, success=False, error=str(exc), trace=_serialize_trace(request_id), metadata={"failure_category": exc.failure_category, "authoritative": exc.authoritative, "retryable": exc.retryable})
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
                trace=_serialize_trace(request_id),
                metadata={"failure_category": "workflow_contract", "authoritative": True},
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
        _session_customer_ids[session_id] = customer_id
        context = AgentContext(request_id=request_id, session_id=session_id, user_id=actor)
        try:
            workflow = real_agent.workflow_registry.get("fraud_investigation")
            result = workflow.execute(
                {"workflow": "fraud_investigation", "query": payload.query, "query_kind": "investigation", "customer_id": customer_id},
                context,
            )
        except PermissionError as exc:
            emit_audit(make_event("request_completed", request_id=request_id, session_id=session_id, status="failed", metadata={"endpoint": "fraud_investigate", "failure_category": "authorization"}))
            return FraudInvestigationResponse(request_id=request_id, session_id=session_id, user_id=actor, success=False, error=str(exc), trace=_serialize_trace(request_id))
        except WorkflowExecutionError as exc:
            emit_audit(make_event("request_completed", request_id=request_id, session_id=session_id, status="failed", metadata={"endpoint": "fraud_investigate", "failure_category": exc.failure_category}))
            return FraudInvestigationResponse(request_id=request_id, session_id=session_id, user_id=actor, success=False, error=str(exc), trace=_serialize_trace(request_id), metadata={"failure_category": exc.failure_category, "authoritative": exc.authoritative, "retryable": exc.retryable})
        except Exception:
            logger.exception("api.fraud.unhandled_error", extra={"request_id": request_id, "session_id": session_id})
            emit_audit(make_event("request_completed", request_id=request_id, session_id=session_id, status="failed", metadata={"endpoint": "fraud_investigate", "failure_category": "infrastructure"}))
            return FraudInvestigationResponse(request_id=request_id, session_id=session_id, user_id=actor, success=False, error="Fraud investigation could not be completed because the required fraud data source is unavailable.", trace=_serialize_trace(request_id), metadata={"failure_category": "infrastructure", "authoritative": True, "retryable": False})

        rag_references, rag_retrieval = _retrieve_rag_references(real_agent, payload.query)
        if result.status == "partial":
            failed_resources = result.unavailable_resources
            error = (
                "Investigation is partial; required Neo4j graph evidence is "
                f"unavailable for: {', '.join(failed_resources)}. "
                "No final risk classification was produced."
            )
            emit_audit(make_event(
                "request_completed",
                request_id=request_id,
                session_id=session_id,
                status="partial",
                metadata={
                    "endpoint": "fraud_investigate",
                    "customer_id": customer_id,
                    "failed_resources": failed_resources,
                },
            ))
            trace = _serialize_trace(request_id)
            investigation = _build_investigation_payload(
                result,
                request_id,
                rag_references,
                trace,
            )
            return FraudInvestigationResponse(
                request_id=request_id,
                session_id=session_id,
                user_id=actor,
                success=False,
                investigation=investigation,
                rag_references=rag_references,
                rag_retrieval=rag_retrieval,
                error=error,
                trace=trace,
                metadata={
                    "workflow": "fraud_investigation",
                    "selected_mode": "workflow",
                    "status": result.status,
                    "evidence_availability": result.evidence_availability,
                    "authoritative": True,
                    "retryable": True,
                },
            )
        emit_audit(make_event("request_completed", request_id=request_id, session_id=session_id, status="completed", metadata={"endpoint": "fraud_investigate", "customer_id": customer_id}))
        trace = _serialize_trace(request_id)
        investigation = _build_investigation_payload(
            result,
            request_id,
            rag_references,
            trace,
        )
        return FraudInvestigationResponse(request_id=request_id, session_id=session_id, user_id=actor, success=True, investigation=investigation, rag_references=rag_references, rag_retrieval=rag_retrieval, trace=trace, metadata={"workflow": "fraud_investigation", "selected_mode": "workflow", "status": result.status, "unsupported_identifiers": unsupported_ids})

    if re.search(r"\b(investigate|investigation|suspicious|customer)\b", payload.query, re.IGNORECASE):
        emit_audit(make_event("request_completed", request_id=request_id, session_id=session_id, status="failed", metadata={"endpoint": "fraud_investigate", "failure_category": "missing_customer"}))
        return FraudInvestigationResponse(
            request_id=request_id,
            session_id=session_id,
            user_id=actor,
            success=False,
            error="A customer ID is required for this investigation request.",
            trace=_serialize_trace(request_id),
            metadata={"failure_category": "missing_customer", "authoritative": True, "retryable": True},
        )

    response = real_agent.run(payload.query, session_id=session_id, user_id=actor, request_id=request_id)
    emit_audit(make_event(
        "request_completed",
        request_id=request_id,
        session_id=session_id,
        status="completed" if response.success else "failed",
        metadata={"endpoint": "fraud_investigate"},
    ))
    rag_references = _extract_rag_references(response.output)
    trace = [_serialize_trace(request_id) if False else redact_sensitive_data(asdict(item) if hasattr(item, "__dataclass_fields__") else item) for item in (response.trace or [])]
    rag_retrieval = {
        "status": "retrieved" if rag_references else "no_results",
        "returned_count": len(rag_references),
        "references": rag_references,
        "error": None,
    }
    return FraudInvestigationResponse(request_id=request_id, session_id=session_id, user_id=response.metadata.get("user_id") or actor, success=response.success, output=redact_sensitive_data(response.output), rag_references=rag_references, rag_retrieval=rag_retrieval, trace=trace, error=redact_sensitive_data(response.error), metadata=redact_sensitive_data(response.metadata))


@app.get("/api/v1/dashboard/overview", response_model=DashboardOverviewResponse)
def dashboard_overview():
    """Return bounded SQLite aggregates and independently verified source status."""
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
def system_status():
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
def get_orchestration_trace(request_id: str):
    events = []
    for event in get_events():
        payload = redact_sensitive_data(asdict(event))
        if event.request_id == request_id or event.orchestration_id == request_id:
            events.append(payload)
    return {"request_id": request_id, "events": events}
