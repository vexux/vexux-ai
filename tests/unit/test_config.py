import os
import pytest
from core.config import load_config_from_env, _parse_bool, _parse_int, get_config
import core.config as config_module


def test_default_config(monkeypatch):
    # Keep this test independent of the repository's private .env.
    monkeypatch.setenv("MODEL_PROVIDER", "fake")
    for k in ["MODEL_PROVIDER","ENABLE_AUTONOMOUS_DELEGATION","MAX_AUTONOMOUS_DELEGATIONS","AGENT_MAX_PARALLEL_TASKS","PERSISTENT_MEMORY_DB","ENABLE_KNOWLEDGE_GRAPH","ENABLE_LOCAL_RAG_INFERENCE"]:
        if k != "MODEL_PROVIDER":
            monkeypatch.delenv(k, raising=False)
    cfg = load_config_from_env()
    assert cfg.model_provider == "fake"
    assert cfg.autonomous_delegation_enabled is False
    assert cfg.max_autonomous_delegations == 4
    assert cfg.max_parallel_tasks == 1
    assert cfg.persistent_memory_db is None
    assert cfg.knowledge_graph_enabled is False
    assert cfg.local_rag_inference_enabled is False


def test_mysql_database_has_no_application_specific_default(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("MODEL_PROVIDER=fake\n", encoding="utf-8")
    monkeypatch.setattr(config_module, "_ENV_FILE", env_file)
    monkeypatch.setenv("MODEL_PROVIDER", "fake")
    monkeypatch.delenv("MYSQL_DATABASE", raising=False)

    assert load_config_from_env().mysql_database is None


def test_core_sql_registration_uses_generic_resource_configuration(monkeypatch, tmp_path):
    import sqlite3
    from core.composition import create_agent

    database = tmp_path / "generic.sqlite"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE records (id INTEGER)")

    env_file = tmp_path / ".env"
    env_file.write_text("MODEL_PROVIDER=fake\n", encoding="utf-8")
    monkeypatch.setattr(config_module, "_ENV_FILE", env_file)
    monkeypatch.setenv("MODEL_PROVIDER", "fake")
    monkeypatch.setenv("SQL_DATABASE_PATH", str(database))

    agent = create_agent()

    source = agent.execution_manager.knowledge_source_registry.get("sql")
    assert source.default_query is None
    assert source.aliases == ("sqlite database",)
    assert "business_db" not in {
        item["name"] for item in agent.execution_manager.knowledge_source_registry.describe_sources()
    }


def test_fraud_composition_uses_sqlite_without_mysql_configuration(monkeypatch, tmp_path):
    from apps.fraud.real import create_real_agent

    env_file = tmp_path / ".env"
    env_file.write_text("MODEL_PROVIDER=fake\n", encoding="utf-8")
    monkeypatch.setattr(config_module, "_ENV_FILE", env_file)
    for name, value in {
        "MODEL_PROVIDER": "fake",
        "NEO4J_URI": "bolt://localhost:7687",
        "NEO4J_USERNAME": "neo4j",
        "NEO4J_PASSWORD": "test-password",
        "SQL_DATABASE_PATH": str(tmp_path / "not-seeded.db"),
    }.items():
        monkeypatch.setenv(name, value)
    for name in (
        "MYSQL_HOST",
        "MYSQL_PORT",
        "MYSQL_USER",
        "MYSQL_PASSWORD",
        "MYSQL_DATABASE",
    ):
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(FileNotFoundError, match="init-sqlite"):
        create_real_agent()


def test_local_rag_inference_is_explicitly_configured(monkeypatch):
    monkeypatch.setenv("ENABLE_LOCAL_RAG_INFERENCE", "1")
    assert load_config_from_env().local_rag_inference_enabled is True


def test_support_policy_settings_are_loaded_and_validated(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("MODEL_PROVIDER=fake\n", encoding="utf-8")
    monkeypatch.setattr(config_module, "_ENV_FILE", env_file)
    monkeypatch.setenv("MODEL_PROVIDER", "fake")
    for name in (
        "SUPPORT_POLICY_DB_PATH",
        "SUPPORT_POLICY_TOP_K",
        "SUPPORT_POLICY_RELEVANCE_THRESHOLD",
        "SUPPORT_POLICY_CHUNK_SIZE",
        "SUPPORT_POLICY_CHUNK_OVERLAP",
    ):
        monkeypatch.delenv(name, raising=False)

    defaults = load_config_from_env()
    assert defaults.support_policy_db_path == str(
        config_module._DEFAULT_SUPPORT_POLICY_DB_PATH
    )
    assert defaults.support_policy_top_k == 3
    assert defaults.support_policy_relevance_threshold == 0.5
    assert defaults.support_policy_chunk_size == 600
    assert defaults.support_policy_chunk_overlap == 100

    monkeypatch.setenv("SUPPORT_POLICY_DB_PATH", str(tmp_path / "policy.sqlite"))
    monkeypatch.setenv("SUPPORT_POLICY_TOP_K", "5")
    monkeypatch.setenv("SUPPORT_POLICY_RELEVANCE_THRESHOLD", "-0.25")
    monkeypatch.setenv("SUPPORT_POLICY_CHUNK_SIZE", "800")
    monkeypatch.setenv("SUPPORT_POLICY_CHUNK_OVERLAP", "120")
    configured = load_config_from_env()
    assert configured.support_policy_db_path == str(tmp_path / "policy.sqlite")
    assert configured.support_policy_top_k == 5
    assert configured.support_policy_relevance_threshold == -0.25
    assert configured.support_policy_chunk_size == 800
    assert configured.support_policy_chunk_overlap == 120


def test_support_operations_settings_default_closed_and_load_approved_values(
    monkeypatch, tmp_path
):
    env_file = tmp_path / ".env"
    env_file.write_text("MODEL_PROVIDER=fake\n", encoding="utf-8")
    monkeypatch.setattr(config_module, "_ENV_FILE", env_file)
    monkeypatch.setenv("MODEL_PROVIDER", "fake")
    for name in (
        "SUPPORT_OPERATIONS_DB_PATH",
        "SUPPORT_FRAUD_REFERRAL_CATEGORIES",
        "SUPPORT_ESCALATION_RECIPIENTS",
    ):
        monkeypatch.delenv(name, raising=False)

    defaults = load_config_from_env()
    assert defaults.support_operations_db_path == str(
        config_module._DEFAULT_SUPPORT_OPERATIONS_DB_PATH
    )
    assert defaults.support_fraud_referral_categories == ()
    assert defaults.support_escalation_recipients == ()

    database = tmp_path / "operations.sqlite3"
    monkeypatch.setenv("SUPPORT_OPERATIONS_DB_PATH", str(database))
    monkeypatch.setenv(
        "SUPPORT_FRAUD_REFERRAL_CATEGORIES",
        "suspicious_activity, account_question",
    )
    monkeypatch.setenv(
        "SUPPORT_ESCALATION_RECIPIENTS",
        "support-supervisor,team.lead",
    )
    configured = load_config_from_env()
    assert configured.support_operations_db_path == str(database)
    assert configured.support_fraud_referral_categories == (
        "suspicious_activity",
        "account_question",
    )
    assert configured.support_escalation_recipients == (
        "support-supervisor",
        "team.lead",
    )


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("SUPPORT_FRAUD_REFERRAL_CATEGORIES", "Suspicious Activity"),
        ("SUPPORT_FRAUD_REFERRAL_CATEGORIES", "suspicious,suspicious"),
        ("SUPPORT_ESCALATION_RECIPIENTS", "invalid recipient"),
        ("SUPPORT_ESCALATION_RECIPIENTS", "lead,lead"),
        ("SUPPORT_ESCALATION_RECIPIENTS", "Lead,lead"),
    ],
)
def test_support_operations_reject_invalid_approval_configuration(
    monkeypatch, tmp_path, name, value
):
    env_file = tmp_path / ".env"
    env_file.write_text("MODEL_PROVIDER=fake\n", encoding="utf-8")
    monkeypatch.setattr(config_module, "_ENV_FILE", env_file)
    monkeypatch.setenv("MODEL_PROVIDER", "fake")
    monkeypatch.setenv(name, value)

    with pytest.raises(ValueError):
        load_config_from_env()


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("SUPPORT_POLICY_TOP_K", "0"),
        ("SUPPORT_POLICY_RELEVANCE_THRESHOLD", "nan"),
        ("SUPPORT_POLICY_CHUNK_SIZE", "99"),
    ],
)
def test_support_policy_numeric_settings_reject_invalid_values(
    monkeypatch, tmp_path, name, value
):
    env_file = tmp_path / ".env"
    env_file.write_text("MODEL_PROVIDER=fake\n", encoding="utf-8")
    monkeypatch.setattr(config_module, "_ENV_FILE", env_file)
    monkeypatch.setenv("MODEL_PROVIDER", "fake")
    monkeypatch.setenv(name, value)

    with pytest.raises(ValueError):
        load_config_from_env()


def test_support_policy_chunk_overlap_must_be_less_than_chunk_size(
    monkeypatch, tmp_path
):
    env_file = tmp_path / ".env"
    env_file.write_text("MODEL_PROVIDER=fake\n", encoding="utf-8")
    monkeypatch.setattr(config_module, "_ENV_FILE", env_file)
    monkeypatch.setenv("MODEL_PROVIDER", "fake")
    monkeypatch.setenv("SUPPORT_POLICY_CHUNK_SIZE", "100")
    monkeypatch.setenv("SUPPORT_POLICY_CHUNK_OVERLAP", "100")

    with pytest.raises(ValueError, match="SUPPORT_POLICY_CHUNK_OVERLAP"):
        load_config_from_env()


def test_boolean_parsing_true_values():
    for val in ("1","true","yes","on","TRUE","Yes"):
        assert _parse_bool(val) is True


def test_boolean_parsing_false_values():
    for val in (None, "0","false","no","off",""):
        assert _parse_bool(val) is False


def test_boolean_parsing_invalid():
    with pytest.raises(ValueError):
        _parse_bool("notabool")


def test_int_parsing_and_bounds():
    assert _parse_int("5", default=4, min_value=1, max_value=10) == 5
    assert _parse_int(None, default=3, min_value=1, max_value=10) == 3
    with pytest.raises(ValueError):
        _parse_int("-1", default=1, min_value=1, max_value=10)
    with pytest.raises(ValueError):
        _parse_int("100", default=1, min_value=1, max_value=10)
    with pytest.raises(ValueError):
        _parse_int("notint", default=1)


def test_get_config_caching(monkeypatch):
    # Ensure get_config returns a Config instance and caching works
    monkeypatch.setenv("MODEL_PROVIDER", "fake")
    cfg1 = get_config()
    cfg2 = get_config()
    assert cfg1 is cfg2


def test_local_env_values_are_loaded_without_mutating_process_environment(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "MODEL_PROVIDER=mistral\nMISTRAL_API_KEY=local-key\nMYSQL_PASSWORD=local-secret\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(config_module, "_ENV_FILE", env_file)
    monkeypatch.delenv("MODEL_PROVIDER", raising=False)
    monkeypatch.delenv("MYSQL_PASSWORD", raising=False)

    cfg = load_config_from_env()

    assert cfg.model_provider == "mistral"
    assert cfg.mistral_api_key == "local-key"
    assert cfg.mysql_password == "local-secret"
    assert os.getenv("MYSQL_PASSWORD") is None
    assert "local-secret" not in repr(cfg)
    assert "local-key" not in repr(cfg)


def test_process_environment_overrides_local_env(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "MODEL_PROVIDER=fake\nMYSQL_HOST=from-dotenv\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(config_module, "_ENV_FILE", env_file)
    monkeypatch.setenv("MODEL_PROVIDER", "mistral")
    monkeypatch.setenv("MYSQL_HOST", "from-process")

    cfg = load_config_from_env()

    assert cfg.model_provider == "mistral"
    assert cfg.mysql_host == "from-process"


def test_fresh_process_loads_dotenv_configuration(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "MODEL_PROVIDER=fake\nNEO4J_URI=bolt://fresh-process\n"
        "NEO4J_USERNAME=fresh-user\nNEO4J_PASSWORD=fresh-secret\n"
        "MYSQL_PASSWORD=mysql-secret\nMISTRAL_API_KEY=mistral-secret\n",
        encoding="utf-8",
    )
    script = (
        "from pathlib import Path\n"
        "import core.config as config\n"
        f"config._ENV_FILE = Path(r'{env_file}')\n"
        "value = config.load_config_from_env()\n"
        "assert value.neo4j_uri == 'bolt://fresh-process'\n"
        "assert value.mysql_password == 'mysql-secret'\n"
        "assert value.mistral_api_key == 'mistral-secret'\n"
        "print(value.model_provider, 'credentials-loaded')\n"
    )
    import subprocess
    import sys

    child_env = os.environ.copy()
    child_env.pop("MODEL_PROVIDER", None)
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        env=child_env,
        check=True,
    )

    assert result.stdout.strip() == "fake credentials-loaded"
    assert "fresh-secret" not in result.stdout
    assert "mistral-secret" not in result.stdout


def test_missing_real_credentials_are_reported_by_real_composition(monkeypatch):
    from apps.fraud.real import create_real_agent

    for name in (
        "NEO4J_URI",
        "NEO4J_USERNAME",
        "NEO4J_PASSWORD",
    ):
        monkeypatch.setenv(name, "")

    with pytest.raises(ValueError, match="NEO4J_URI must be configured"):
        create_real_agent()


def test_dotenv_mistral_configuration_selects_mistral_provider(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "MODEL_PROVIDER=mistral\nMISTRAL_API_KEY=local-key\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(config_module, "_ENV_FILE", env_file)
    monkeypatch.delenv("MODEL_PROVIDER", raising=False)
    monkeypatch.delenv("MISTRAL_API_KEY", raising=False)

    from core.composition import create_agent

    agent = create_agent()

    assert agent.planner.model_gateway.provider.name == "mistral"


def test_ollama_configuration_selects_ollama_provider(monkeypatch):
    monkeypatch.setenv("MODEL_PROVIDER", "ollama")
    monkeypatch.setenv("OLLAMA_HOST", "http://ollama.test:11434")
    monkeypatch.setenv("OLLAMA_MODEL", "qwen2.5:0.5b")

    from core.composition import create_agent

    agent = create_agent()
    provider = agent.planner.model_gateway.provider

    assert provider.name == "ollama"
    assert provider.host == "http://ollama.test:11434"
    assert provider.model_name == "qwen2.5:0.5b"
