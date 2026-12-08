"""Centralized configuration parsing and validation.

Provides a small Config dataclass and helper functions to parse environment
variables consistently across the application. This module intentionally
avoids including secrets in repr/serialization.
"""
from dataclasses import dataclass, field
import math
import os
from pathlib import Path
import re
from typing import Optional

from dotenv import dotenv_values


_ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
SUPPORTED_MODEL_PROVIDERS = frozenset(
    {"fake", "ollama", "mistral", "qwen", "qwen3", "llama_cpp"}
)
_DEFAULT_QWEN3_MODEL_PATH = (
    Path.home()
    / ".cache"
    / "modelscope"
    / "models"
    / "Qwen--Qwen3-4B"
    / "snapshots"
    / "master"
)
_DEFAULT_QWEN3_FALLBACK_MODEL_PATH = (
    Path.home()
    / ".cache"
    / "modelscope"
    / "models"
    / "Qwen--Qwen3-0.6B"
    / "snapshots"
    / "master"
)
_DEFAULT_LLAMA_CPP_MODEL_PATH = (
    Path(__file__).resolve().parents[1]
    / "models"
    / "gguf"
    / "Qwen3-1.7B-Q4_K_M.gguf"
)
_DEFAULT_RAG_EMBEDDING_MODEL_PATH = (
    Path(__file__).resolve().parents[1]
    / "models"
    / "embeddings"
    / "bge-small-en-v1.5"
)
_DEFAULT_SUPPORT_POLICY_DB_PATH = (
    Path(__file__).resolve().parents[1]
    / "data"
    / "support_policy"
    / "policy_library.sqlite3"
)
_DEFAULT_SUPPORT_OPERATIONS_DB_PATH = (
    Path(__file__).resolve().parents[1]
    / "data"
    / "support_operations"
    / "support_operations.sqlite3"
)


def _local_env_values() -> dict[str, str]:
    """Read local development values without overriding process variables."""
    if not _ENV_FILE.is_file():
        return {}
    return {
        key: value
        for key, value in dotenv_values(_ENV_FILE).items()
        if key and value is not None
    }


def _parse_bool(value: Optional[str]) -> bool:
    if value is None:
        return False
    val = str(value).strip().lower()
    if val in ("1", "true", "yes", "on"):
        return True
    if val in ("0", "false", "no", "off", ""):
        return False
    raise ValueError(f"Invalid boolean value: {value}")


def _parse_int(value: Optional[str], default: int, min_value: int = 1, max_value: Optional[int] = None) -> int:
    if value is None or str(value).strip() == "":
        return default
    try:
        v = int(value)
    except Exception as exc:
        raise ValueError(f"Invalid integer value: {value}") from exc
    if v < min_value:
        raise ValueError(f"Integer value {v} below minimum {min_value}")
    if max_value is not None and v > max_value:
        raise ValueError(f"Integer value {v} exceeds maximum {max_value}")
    return v


def _parse_float(
    value: Optional[str],
    default: float,
    min_value: float,
    max_value: float,
) -> float:
    if value is None or str(value).strip() == "":
        return default
    try:
        parsed = float(value)
    except Exception as exc:
        raise ValueError(f"Invalid float value: {value}") from exc
    if not math.isfinite(parsed) or not min_value <= parsed <= max_value:
        raise ValueError(
            f"Float value must be between {min_value} and {max_value}"
        )
    return parsed


@dataclass
class Config:
    model_provider: str = "fake"
    fake_model: str = "fake-model"
    mistral_model: str = "mistral-small-latest"
    mistral_api_key: Optional[str] = None
    ollama_host: str = "http://127.0.0.1:11434"
    ollama_model: str = "llama3.2"
    qwen_model: str = "Qwen/Qwen2.5-0.5B-Instruct"
    qwen_adapter_path: str = "models/checkpoints"
    qwen3_model_path: str = str(_DEFAULT_QWEN3_MODEL_PATH)
    qwen3_fallback_model_path: str = str(_DEFAULT_QWEN3_FALLBACK_MODEL_PATH)
    qwen3_max_input_tokens: int = 1024
    qwen3_max_new_tokens: int = 128
    llama_cpp_model_path: str = str(_DEFAULT_LLAMA_CPP_MODEL_PATH)
    llama_cpp_n_ctx: int = 2048
    llama_cpp_n_threads: int = 4
    llama_cpp_max_new_tokens: int = 256
    rag_embedding_model_id: str = "BAAI/bge-small-en-v1.5"
    rag_embedding_model_path: str = str(_DEFAULT_RAG_EMBEDDING_MODEL_PATH)
    support_policy_db_path: str = str(_DEFAULT_SUPPORT_POLICY_DB_PATH)
    support_policy_top_k: int = 3
    support_policy_relevance_threshold: float = 0.5
    support_policy_chunk_size: int = 600
    support_policy_chunk_overlap: int = 100
    support_operations_db_path: str = str(_DEFAULT_SUPPORT_OPERATIONS_DB_PATH)
    support_fraud_referral_categories: tuple[str, ...] = ()
    support_escalation_recipients: tuple[str, ...] = ()
    autonomous_delegation_enabled: bool = False
    max_autonomous_delegations: int = 4
    max_parallel_tasks: int = 1
    persistent_memory_db: Optional[str] = None
    observability_db_path: str = "data/observability/vexux_observability.db"
    knowledge_graph_enabled: bool = False
    neo4j_uri: Optional[str] = None
    neo4j_username: Optional[str] = None
    neo4j_password: Optional[str] = None
    neo4j_database: Optional[str] = None
    neo4j_graph_name: str = "neo4j"
    sql_database_path: Optional[str] = None
    mysql_host: str = "127.0.0.1"
    mysql_port: int = 3306
    mysql_user: str = "vexux_app"
    mysql_password: Optional[str] = None
    mysql_database: Optional[str] = None
    local_rag_inference_enabled: bool = False

    # Hide potential secrets from default repr by overriding
    def __repr__(self) -> str:  # pragma: no cover - trivial
        return (
            f"Config(model_provider={self.model_provider!r}, "
            f"fake_model={self.fake_model!r}, "
            f"mistral_model={self.mistral_model!r}, "
            f"mistral_api_key={'<set>' if self.mistral_api_key else None}, "
            f"ollama_host={self.ollama_host!r}, "
            f"ollama_model={self.ollama_model!r}, "
            f"qwen_model={self.qwen_model!r}, "
            f"autonomous_delegation_enabled={self.autonomous_delegation_enabled!r}, "
            f"max_autonomous_delegations={self.max_autonomous_delegations!r}, "
            f"max_parallel_tasks={self.max_parallel_tasks!r}, "
            f"persistent_memory_db={'<set>' if self.persistent_memory_db else None}, "
            f"knowledge_graph_enabled={self.knowledge_graph_enabled!r})"
        )


@dataclass(frozen=True)
class AuthConfig:
    """Local authentication settings, kept separate from model configuration."""

    mode: str = "disabled"
    environment: str = "unset"
    session_ttl_seconds: int = 1800
    cookie_secure: bool = False
    admin_username: str = "admin"
    admin_password: str | None = field(default=None, repr=False)
    support_username: str = "support"
    support_password: str | None = field(default=None, repr=False)


def load_auth_config_from_env() -> AuthConfig:
    """Load synthetic-auth settings without requiring model-provider config."""
    local_values = _local_env_values()

    def e(name: str) -> Optional[str]:
        value = os.getenv(name)
        return value if value is not None else local_values.get(name)

    mode = (e("VEXUX_AUTH_MODE") or "disabled").strip().lower()
    if mode not in {"disabled", "demo"}:
        raise ValueError("VEXUX_AUTH_MODE must be 'disabled' or 'demo'.")
    environment_values = [
        value.strip().lower()
        for value in (e("APP_ENV"), e("ENVIRONMENT"))
        if value and value.strip()
    ]
    if any(value in {"prod", "production"} for value in environment_values):
        environment = "production"
    elif any(
        value not in {"development", "local", "demo", "test"}
        for value in environment_values
    ):
        environment = next(
            value
            for value in environment_values
            if value not in {"development", "local", "demo", "test"}
        )
    else:
        environment = environment_values[0] if environment_values else "unset"

    demo_defaults_enabled = mode == "demo" and environment in {
        "development",
        "local",
        "demo",
        "test",
    }

    def credential(name: str, default: str | None) -> str | None:
        value = e(name)
        if value is not None:
            return value
        return default if demo_defaults_enabled else None

    return AuthConfig(
        mode=mode,
        environment=environment,
        session_ttl_seconds=_parse_int(
            e("VEXUX_AUTH_SESSION_TTL_SECONDS"),
            default=1800,
            min_value=60,
            max_value=28800,
        ),
        cookie_secure=_parse_bool(e("VEXUX_AUTH_COOKIE_SECURE")),
        admin_username=credential("VEXUX_DEMO_ADMIN_USERNAME", "admin") or "",
        admin_password=credential("VEXUX_DEMO_ADMIN_PASSWORD", "admin123"),
        support_username=credential("VEXUX_DEMO_SUPPORT_USERNAME", "support") or "",
        support_password=credential("VEXUX_DEMO_SUPPORT_PASSWORD", "support123"),
    )


def load_config_from_env(prefix: str = "") -> Config:
    """Load configuration from environment variables.

    prefix may be used by callers to namespace variables (unused by default).
    """
    local_values = _local_env_values()

    def e(name: str) -> Optional[str]:
        key = prefix + name
        process_value = os.getenv(key)
        if process_value is not None:
            return process_value
        return local_values.get(key)

    model_provider_value = e("MODEL_PROVIDER")
    if not model_provider_value or not model_provider_value.strip():
        raise ValueError(
            "MODEL_PROVIDER must be explicitly configured as one of: "
            + ", ".join(sorted(SUPPORTED_MODEL_PROVIDERS))
            + ". Set it in the process environment or repository .env."
        )
    model_provider = model_provider_value.strip().lower()
    if model_provider not in SUPPORTED_MODEL_PROVIDERS:
        raise ValueError(
            f"Unsupported MODEL_PROVIDER '{model_provider_value}'. Expected one of: "
            + ", ".join(sorted(SUPPORTED_MODEL_PROVIDERS))
            + "."
        )
    fake_model = e("FAKE_MODEL") or "fake-model"
    mistral_model = e("MISTRAL_MODEL") or "mistral-small-latest"
    mistral_api_key = e("MISTRAL_API_KEY") or None
    ollama_host = e("OLLAMA_HOST") or "http://127.0.0.1:11434"
    ollama_model = e("OLLAMA_MODEL") or "llama3.2"
    qwen_model = e("QWEN_MODEL") or "Qwen/Qwen2.5-0.5B-Instruct"
    qwen_adapter_path = e("QWEN_ADAPTER_PATH") or "models/checkpoints"
    qwen3_model_path = e("QWEN3_MODEL_PATH") or str(_DEFAULT_QWEN3_MODEL_PATH)
    qwen3_fallback_model_path = (
        e("QWEN3_FALLBACK_MODEL_PATH")
        or str(_DEFAULT_QWEN3_FALLBACK_MODEL_PATH)
    )
    qwen3_max_input_tokens = _parse_int(
        e("QWEN3_MAX_INPUT_TOKENS"), default=1024, min_value=1, max_value=32768
    )
    qwen3_max_new_tokens = _parse_int(
        e("QWEN3_MAX_NEW_TOKENS"), default=128, min_value=1, max_value=4096
    )
    llama_cpp_model_path = (
        e("LLAMA_CPP_MODEL_PATH") or str(_DEFAULT_LLAMA_CPP_MODEL_PATH)
    )
    llama_cpp_n_ctx = _parse_int(
        e("LLAMA_CPP_N_CTX"), default=2048, min_value=1, max_value=8192
    )
    llama_cpp_n_threads = _parse_int(
        e("LLAMA_CPP_N_THREADS"), default=4, min_value=1, max_value=16
    )
    llama_cpp_max_new_tokens = _parse_int(
        e("LLAMA_CPP_MAX_NEW_TOKENS"),
        default=256,
        min_value=1,
        max_value=1024,
    )
    rag_embedding_model_id = (
        e("RAG_EMBEDDING_MODEL_ID") or "BAAI/bge-small-en-v1.5"
    )
    rag_embedding_model_path = (
        e("RAG_EMBEDDING_MODEL_PATH")
        or str(_DEFAULT_RAG_EMBEDDING_MODEL_PATH)
    )
    support_policy_db_path = (
        e("SUPPORT_POLICY_DB_PATH") or str(_DEFAULT_SUPPORT_POLICY_DB_PATH)
    )
    support_policy_top_k = _parse_int(
        e("SUPPORT_POLICY_TOP_K"),
        default=3,
        min_value=1,
        max_value=10,
    )
    support_policy_relevance_threshold = _parse_float(
        e("SUPPORT_POLICY_RELEVANCE_THRESHOLD"),
        default=0.5,
        min_value=-1.0,
        max_value=1.0,
    )
    support_policy_chunk_size = _parse_int(
        e("SUPPORT_POLICY_CHUNK_SIZE"),
        default=600,
        min_value=100,
        max_value=4000,
    )
    support_policy_chunk_overlap = _parse_int(
        e("SUPPORT_POLICY_CHUNK_OVERLAP"),
        default=100,
        min_value=0,
        max_value=3999,
    )
    if support_policy_chunk_overlap >= support_policy_chunk_size:
        raise ValueError(
            "SUPPORT_POLICY_CHUNK_OVERLAP must be smaller than "
            "SUPPORT_POLICY_CHUNK_SIZE."
        )
    support_fraud_referral_categories = tuple(
        item.strip().lower()
        for item in (e("SUPPORT_FRAUD_REFERRAL_CATEGORIES") or "").split(",")
        if item.strip()
    )
    if len(set(support_fraud_referral_categories)) != len(
        support_fraud_referral_categories
    ):
        raise ValueError("SUPPORT_FRAUD_REFERRAL_CATEGORIES must be unique.")
    if any(
        not re.fullmatch(r"[a-z][a-z0-9_-]{1,47}", item)
        for item in support_fraud_referral_categories
    ):
        raise ValueError(
            "SUPPORT_FRAUD_REFERRAL_CATEGORIES contains an invalid category."
        )
    support_escalation_recipients = tuple(
        item.strip()
        for item in (e("SUPPORT_ESCALATION_RECIPIENTS") or "").split(",")
        if item.strip()
    )
    if len({item.casefold() for item in support_escalation_recipients}) != len(
        support_escalation_recipients
    ):
        raise ValueError("SUPPORT_ESCALATION_RECIPIENTS must be unique.")
    if any(
        not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:@-]{0,127}", item)
        for item in support_escalation_recipients
    ):
        raise ValueError("SUPPORT_ESCALATION_RECIPIENTS contains an invalid value.")
    support_operations_db_path = (
        e("SUPPORT_OPERATIONS_DB_PATH")
        or str(_DEFAULT_SUPPORT_OPERATIONS_DB_PATH)
    )

    autonomous_delegation_enabled = _parse_bool(e("ENABLE_AUTONOMOUS_DELEGATION"))

    max_autonomous_delegations = _parse_int(e("MAX_AUTONOMOUS_DELEGATIONS"), default=4, min_value=1, max_value=32)

    max_parallel_tasks = _parse_int(e("AGENT_MAX_PARALLEL_TASKS"), default=1, min_value=1, max_value=32)

    persistent_memory_db = e("PERSISTENT_MEMORY_DB") or None
    observability_db_path = e("OBSERVABILITY_DB_PATH") or "data/observability/vexux_observability.db"

    knowledge_graph_enabled = _parse_bool(e("ENABLE_KNOWLEDGE_GRAPH"))
    neo4j_uri = e("NEO4J_URI") or None
    neo4j_username = e("NEO4J_USERNAME") or None
    neo4j_password = e("NEO4J_PASSWORD") or None
    neo4j_database = e("NEO4J_DATABASE") or None
    neo4j_graph_name = e("NEO4J_GRAPH_NAME") or "neo4j"
    sql_database_path = e("SQL_DATABASE_PATH") or None
    mysql_host = e("MYSQL_HOST") or "127.0.0.1"
    mysql_port = _parse_int(e("MYSQL_PORT"), default=3306, min_value=1, max_value=65535)
    mysql_user = e("MYSQL_USER") or "vexux_app"
    mysql_password = e("MYSQL_PASSWORD") or None
    mysql_database = e("MYSQL_DATABASE") or None
    local_rag_inference_enabled = _parse_bool(e("ENABLE_LOCAL_RAG_INFERENCE"))

    return Config(
        model_provider=model_provider,
        fake_model=fake_model,
        mistral_model=mistral_model,
        mistral_api_key=mistral_api_key,
        ollama_host=ollama_host,
        ollama_model=ollama_model,
        qwen_model=qwen_model,
        qwen_adapter_path=qwen_adapter_path,
        qwen3_model_path=qwen3_model_path,
        qwen3_fallback_model_path=qwen3_fallback_model_path,
        qwen3_max_input_tokens=qwen3_max_input_tokens,
        qwen3_max_new_tokens=qwen3_max_new_tokens,
        llama_cpp_model_path=llama_cpp_model_path,
        llama_cpp_n_ctx=llama_cpp_n_ctx,
        llama_cpp_n_threads=llama_cpp_n_threads,
        llama_cpp_max_new_tokens=llama_cpp_max_new_tokens,
        rag_embedding_model_id=rag_embedding_model_id,
        rag_embedding_model_path=rag_embedding_model_path,
        support_policy_db_path=support_policy_db_path,
        support_policy_top_k=support_policy_top_k,
        support_policy_relevance_threshold=support_policy_relevance_threshold,
        support_policy_chunk_size=support_policy_chunk_size,
        support_policy_chunk_overlap=support_policy_chunk_overlap,
        support_operations_db_path=support_operations_db_path,
        support_fraud_referral_categories=support_fraud_referral_categories,
        support_escalation_recipients=support_escalation_recipients,
        autonomous_delegation_enabled=autonomous_delegation_enabled,
        max_autonomous_delegations=max_autonomous_delegations,
        max_parallel_tasks=max_parallel_tasks,
        persistent_memory_db=persistent_memory_db,
        observability_db_path=observability_db_path,
        knowledge_graph_enabled=knowledge_graph_enabled,
        neo4j_uri=neo4j_uri,
        neo4j_username=neo4j_username,
        neo4j_password=neo4j_password,
        neo4j_database=neo4j_database,
        neo4j_graph_name=neo4j_graph_name,
        sql_database_path=sql_database_path,
        mysql_host=mysql_host,
        mysql_port=mysql_port,
        mysql_user=mysql_user,
        mysql_password=mysql_password,
        mysql_database=mysql_database,
        local_rag_inference_enabled=local_rag_inference_enabled,
    )


# Cache config keyed by a snapshot of relevant environment variables.
_cached_config: Optional[Config] = None
_cached_env_snapshot: Optional[tuple] = None


def _env_snapshot(prefix: str = "") -> tuple:
    keys = [
        "MODEL_PROVIDER",
        "FAKE_MODEL",
        "MISTRAL_MODEL",
        "MISTRAL_API_KEY",
        "OLLAMA_HOST",
        "OLLAMA_MODEL",
        "QWEN_MODEL",
        "QWEN_ADAPTER_PATH",
        "QWEN3_MODEL_PATH",
        "QWEN3_FALLBACK_MODEL_PATH",
        "QWEN3_MAX_INPUT_TOKENS",
        "QWEN3_MAX_NEW_TOKENS",
        "LLAMA_CPP_MODEL_PATH",
        "LLAMA_CPP_N_CTX",
        "LLAMA_CPP_N_THREADS",
        "LLAMA_CPP_MAX_NEW_TOKENS",
        "RAG_EMBEDDING_MODEL_ID",
        "RAG_EMBEDDING_MODEL_PATH",
        "SUPPORT_POLICY_DB_PATH",
        "SUPPORT_POLICY_TOP_K",
        "SUPPORT_POLICY_RELEVANCE_THRESHOLD",
        "SUPPORT_POLICY_CHUNK_SIZE",
        "SUPPORT_POLICY_CHUNK_OVERLAP",
        "SUPPORT_OPERATIONS_DB_PATH",
        "SUPPORT_FRAUD_REFERRAL_CATEGORIES",
        "SUPPORT_ESCALATION_RECIPIENTS",
        "ENABLE_AUTONOMOUS_DELEGATION",
        "MAX_AUTONOMOUS_DELEGATIONS",
        "AGENT_MAX_PARALLEL_TASKS",
        "PERSISTENT_MEMORY_DB",
        "OBSERVABILITY_DB_PATH",
        "ENABLE_KNOWLEDGE_GRAPH",
        "NEO4J_URI",
        "NEO4J_USERNAME",
        "NEO4J_PASSWORD",
        "NEO4J_DATABASE",
        "NEO4J_GRAPH_NAME",
        "SQL_DATABASE_PATH",
        "MYSQL_HOST",
        "MYSQL_PORT",
        "MYSQL_USER",
        "MYSQL_PASSWORD",
        "MYSQL_DATABASE",
        "ENABLE_LOCAL_RAG_INFERENCE",
    ]
    local_values = _local_env_values()
    return tuple(
        os.getenv(prefix + key)
        if os.getenv(prefix + key) is not None
        else local_values.get(prefix + key)
        for key in keys
    )


def get_config() -> Config:
    global _cached_config, _cached_env_snapshot
    snapshot = _env_snapshot()
    if _cached_config is not None and _cached_env_snapshot == snapshot:
        return _cached_config
    # Otherwise reload and update cache
    cfg = load_config_from_env()
    _cached_config = cfg
    _cached_env_snapshot = snapshot
    return cfg


def provider_diagnostic(
    config: Config | None = None,
    *,
    provider_metadata: dict[str, str] | None = None,
) -> dict[str, str]:
    """Return safe runtime provider metadata; never include credentials."""
    active = config or get_config()
    diagnostic = {
        "provider": active.model_provider,
        "runtime_mode": (
            "deterministic"
            if active.model_provider == "fake"
            else "local"
            if active.model_provider in {"ollama", "qwen", "qwen3", "llama_cpp"}
            else "remote"
        ),
    }
    if active.model_provider == "fake":
        diagnostic["model"] = getattr(active, "fake_model", "fake-model")
    elif active.model_provider == "ollama":
        diagnostic["model"] = getattr(active, "ollama_model", "llama3.2")
        diagnostic["host"] = getattr(active, "ollama_host", "http://127.0.0.1:11434")
    elif active.model_provider == "mistral":
        diagnostic["model"] = getattr(active, "mistral_model", "mistral-small-latest")
    elif active.model_provider == "qwen":
        diagnostic["model"] = getattr(active, "qwen_model", "Qwen/Qwen2.5-0.5B-Instruct")
        diagnostic["adapter_path"] = getattr(active, "qwen_adapter_path", "models/checkpoints")
    elif active.model_provider == "qwen3":
        diagnostic["model"] = (
            provider_metadata.get("model", "Qwen3-4B")
            if provider_metadata
            else "Qwen3-4B"
        )
        diagnostic["model_selection"] = (
            provider_metadata.get("model_selection", "not_loaded")
            if provider_metadata
            else "not_loaded"
        )
    elif active.model_provider == "llama_cpp":
        diagnostic["model"] = Path(active.llama_cpp_model_path).name
    return diagnostic
