import pytest

from apps.fraud.query_classifier import (
    ConversationContext,
    QueryAction,
    QueryCategory,
    UserRole,
    classify_query,
)


@pytest.mark.parametrize(
    ("query", "category", "action", "customer_id"),
    [
        (
            "Investigate customer C1001",
            QueryCategory.CUSTOMER_INVESTIGATION,
            QueryAction.RUN_INVESTIGATION,
            "C1001",
        ),
        (
            "Assess suspicious activity involving C1002",
            QueryCategory.CUSTOMER_INVESTIGATION,
            QueryAction.RUN_INVESTIGATION,
            "C1002",
        ),
        (
            "Show transactions for C1001",
            QueryCategory.CUSTOMER_EVIDENCE,
            QueryAction.RETRIEVE_CUSTOMER_EVIDENCE,
            "C1001",
        ),
        (
            "What alerts does C1001 have?",
            QueryCategory.CUSTOMER_EVIDENCE,
            QueryAction.RETRIEVE_CUSTOMER_EVIDENCE,
            "C1001",
        ),
        (
            "Explain the fraud investigation policy.",
            QueryCategory.FRAUD_POLICY,
            QueryAction.RETRIEVE_POLICY,
            None,
        ),
        (
            "Analyze suspicious transaction patterns",
            QueryCategory.FRAUD_ANALYSIS,
            QueryAction.CLARIFY,
            None,
        ),
        (
            "Why is C1001 high risk?",
            QueryCategory.CUSTOMER_EVIDENCE,
            QueryAction.RETRIEVE_RISK_ASSESSMENT,
            "C1001",
        ),
        (
            "Compare C1001 and C1002",
            QueryCategory.FRAUD_ANALYSIS,
            QueryAction.ANALYZE_FRAUD,
            "C1001",
        ),
        (
            "How can a person develop a scalable product in Python?",
            QueryCategory.UNSUPPORTED_QUERY,
            QueryAction.REJECT,
            None,
        ),
        (
            "Investigate this customer",
            QueryCategory.CLARIFICATION_REQUIRED,
            QueryAction.CLARIFY,
            None,
        ),
        (
            "Tell me about C1001",
            QueryCategory.CLARIFICATION_REQUIRED,
            QueryAction.CLARIFY,
            "C1001",
        ),
    ],
)
def test_admin_classifications(query, category, action, customer_id):
    result = classify_query(query, "investigator")

    assert result.role is UserRole.ADMIN
    assert result.category is category
    assert result.action is action
    assert result.customer_id == customer_id


@pytest.mark.parametrize(
    "query",
    [
        "Explain the fraud investigation policy.",
        "How should an open high-severity alert be handled?",
        "What is the transaction-monitoring procedure?",
        "What steps should an investigator follow before escalation?",
        "What should be considered when customers share a device?",
    ],
)
def test_support_policy_and_procedure_queries_are_allowed(query):
    result = classify_query(query, "support_user")

    assert result.category is QueryCategory.FRAUD_POLICY
    assert result.action is QueryAction.RETRIEVE_POLICY
    assert result.role is UserRole.SUPPORT


@pytest.mark.parametrize(
    ("query", "intent"),
    [
        ("Show transactions for C1001", "customer_evidence"),
        ("Investigate customer C1001", "customer_investigation"),
        ("Analyze suspicious transaction patterns for C1001", "customer_evidence"),
    ],
)
def test_support_classification_never_grants_customer_or_analysis_access(query, intent):
    result = classify_query(query, "support")

    assert result.category is QueryCategory.UNSUPPORTED_QUERY
    assert result.action is QueryAction.REJECT
    assert result.intent == intent
    assert result.reason == "role_scope_customer_data_denied"
    assert result.role is UserRole.SUPPORT


@pytest.mark.parametrize(
    ("query", "category"),
    [
        ("", QueryCategory.CLARIFICATION_REQUIRED),
        (" \t\n ", QueryCategory.CLARIFICATION_REQUIRED),
        ("show transactions for C001", QueryCategory.CLARIFICATION_REQUIRED),
        ("Show transactions for C10001", QueryCategory.CLARIFICATION_REQUIRED),
        ("What about C1001?", QueryCategory.CLARIFICATION_REQUIRED),
        ("What about the alerts?", QueryCategory.CLARIFICATION_REQUIRED),
        ("Fraud?", QueryCategory.CLARIFICATION_REQUIRED),
        (
            "How can I build a Python fraud-themed product?",
            QueryCategory.UNSUPPORTED_QUERY,
        ),
    ],
)
def test_edge_cases_are_deterministic_and_conservatively_routed(query, category):
    first = classify_query(query, "admin")
    second = classify_query(query, "ADMIN")

    assert first.category is category
    assert second == first


@pytest.mark.parametrize(
    ("query", "intent", "action"),
    [
        ("What's C1001's risk?", "risk_assessment", QueryAction.RETRIEVE_RISK_ASSESSMENT),
        ("How risky is customer C1001?", "risk_assessment", QueryAction.RETRIEVE_RISK_ASSESSMENT),
        ("Show me C1001's latest transactions.", "transaction_history", QueryAction.RETRIEVE_CUSTOMER_EVIDENCE),
        ("Any suspicious transactions for C1001?", "transaction_analysis", QueryAction.RETRIEVE_CUSTOMER_EVIDENCE),
        ("Which devices are linked to C1001?", "connected_devices", QueryAction.RETRIEVE_CUSTOMER_EVIDENCE),
        ("Check the accounts connected to C1001.", "connected_accounts", QueryAction.RETRIEVE_CUSTOMER_EVIDENCE),
        ("Show alerts for customer C1001.", "alert_lookup", QueryAction.RETRIEVE_CUSTOMER_EVIDENCE),
        ("Tell me about C1001.", "customer_overview", QueryAction.CLARIFY),
        ("Give me a full investigation of C1001.", "comprehensive_investigation", QueryAction.RUN_INVESTIGATION),
    ],
)
def test_targeted_natural_language_classification(query, intent, action):
    result = classify_query(query, "investigator")

    assert result.intent == intent
    assert result.action is action
    assert result.customer_id == "C1001"


def test_follow_up_uses_reliable_customer_context():
    result = classify_query(
        "Which transactions contributed to that?",
        "investigator",
        context=ConversationContext(customer_id="C1001", reliable=True),
    )

    assert result.customer_id == "C1001"
    assert result.intent in {"transaction_history", "transaction_analysis", "customer_evidence"}


def test_support_is_denied_all_targeted_customer_intents():
    for query in (
        "What's C1001's risk?",
        "Show transactions for C1001",
        "Which devices are linked to C1001?",
        "Show alerts for customer C1001.",
        "Investigate C1001 comprehensively.",
    ):
        result = classify_query(query, "support")
        assert result.category is QueryCategory.UNSUPPORTED_QUERY
        assert result.action is QueryAction.REJECT


def test_evidence_request_takes_precedence_over_policy_mention():
    result = classify_query(
        "Show transactions for C1001 and explain the policy",
        "admin",
    )

    assert result.category is QueryCategory.CUSTOMER_EVIDENCE
    assert result.action is QueryAction.RETRIEVE_CUSTOMER_EVIDENCE


def test_policy_question_precedes_generic_investigation_wording():
    result = classify_query(
        "Explain the investigation policy for shared-device alerts",
        "admin",
    )

    assert result.category is QueryCategory.FRAUD_POLICY


@pytest.mark.parametrize(
    ("query", "category", "expected_action"),
    [
        (
            "Show me their transactions",
            QueryCategory.CUSTOMER_EVIDENCE,
            QueryAction.RETRIEVE_CUSTOMER_EVIDENCE,
        ),
        (
            "What about the alerts?",
            QueryCategory.CUSTOMER_EVIDENCE,
            QueryAction.RETRIEVE_CUSTOMER_EVIDENCE,
        ),
        (
            "Investigate further",
            QueryCategory.CUSTOMER_INVESTIGATION,
            QueryAction.RUN_INVESTIGATION,
        ),
    ],
)
def test_reliable_follow_up_context_resolves_customer_reference(
    query,
    category,
    expected_action,
):
    result = classify_query(
        query,
        "admin",
        ConversationContext(customer_id="c1002", reliable=True),
    )

    assert result.category is category
    assert result.action is expected_action
    assert result.customer_id == "C1002"


@pytest.mark.parametrize(
    "context",
    [
        None,
        ConversationContext(customer_id="C1002", reliable=False),
        ConversationContext(customer_id="C12", reliable=True),
    ],
)
def test_unreliable_or_missing_context_does_not_guess_customer(context):
    result = classify_query("Show me their transactions", "admin", context)

    assert result.category is QueryCategory.CLARIFICATION_REQUIRED
    assert result.customer_id is None
    assert "customer_id" in result.missing_information


def test_support_cannot_use_customer_context_to_gain_protected_access():
    result = classify_query(
        "Show me their transactions",
        "support",
        ConversationContext(customer_id="C1001", reliable=True),
    )

    assert result.category is QueryCategory.UNSUPPORTED_QUERY
    assert result.action is QueryAction.REJECT
    assert result.customer_id == "C1001"


def test_classification_result_keeps_internal_reason_separate_from_action():
    result = classify_query("Investigate this customer", "admin")

    assert result.reason == "investigation_target_missing"
    assert result.action is QueryAction.CLARIFY
    assert result.missing_information == ("customer_id",)
