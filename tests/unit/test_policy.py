import pytest

from agent.execution_manager import ExecutionManager
from agent.observer import Observer
from core.contracts.execution import AgentContext, Plan, Task
from core.policy.default import DefaultPolicy, PolicyDecision
from apps.fraud.policy import is_support_customer_data_request


def test_input_policy_rejects_empty_and_oversized_input():
    policy = DefaultPolicy(max_input_length=3)

    assert policy.validate_input(" ").allowed is False
    assert policy.validate_input("toolong").allowed is False
    assert policy.validate_input("ok").allowed is True


def test_plan_and_output_policy_limits_are_controlled():
    policy = DefaultPolicy(max_tasks=1)
    context = AgentContext(request_id="request")
    task = Task(id="task", description="task")

    assert policy.validate_plan(Plan(tasks=[task, task]), context).allowed is False
    assert policy.validate_output({}, context).allowed is False
    assert policy.validate_output("answer", context).allowed is True


def test_execution_denial_is_observable_in_observation_trace():
    class DenyingPolicy(DefaultPolicy):
        def authorize_execution(self, task, context):
            return PolicyDecision(False, "Denied for test.", "test_policy")

    task = Task(id="task", description="task", metadata={"capability": "tool"})
    result = ExecutionManager(policy=DenyingPolicy()).execute(
        task, AgentContext(request_id="request")
    )
    observation = Observer().observe(result, task)

    assert result.success is False
    assert "Policy denied execution" in result.error
    assert observation.metadata == {
        "policy": "test_policy",
        "reason": "Denied for test.",
        "authorization_denied": True,
    }


def test_support_policy_procedure_is_not_treated_as_customer_data_request():
    assert is_support_customer_data_request(
        "What is the transaction-monitoring procedure for open high-severity alerts?"
    ) is False


def test_support_customer_investigation_is_treated_as_customer_data_request():
    assert is_support_customer_data_request(
        "Investigate customer C1001 and identify suspicious connected accounts"
    ) is True


@pytest.mark.parametrize(
    "query",
    [
        "Summarize transaction history",
        "Describe account activity",
        "Explain the linked case",
        "Show payment records",
        "Review risk scores",
        "What is the procedure for analyzing account activity?",
        "What is the policy for this risk score?",
        "Retrieve C-1001",
        "Retrieve C 1001",
    ],
)
def test_support_indirect_customer_data_requests_are_denied(query):
    assert is_support_customer_data_request(query) is True


def test_support_general_policy_question_is_not_customer_data_request():
    assert is_support_customer_data_request(
        "What is the transaction-monitoring procedure for open high-severity alerts?"
    ) is False
