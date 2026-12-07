import pytest

from core.model_gateway.gateway import (
    InvalidModelOutputError,
    ModelGateway,
    ModelProviderError,
)


class StubProvider:
    name = "stub"

    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error

    def generate(self, _prompt, **_kwargs):
        if self.error is not None:
            raise self.error
        return self.response


@pytest.mark.parametrize("response", ["", "  \n\t"])
def test_gateway_rejects_empty_generation(response):
    with pytest.raises(InvalidModelOutputError) as error:
        ModelGateway(StubProvider(response=response)).generate("prompt")

    assert error.value.code == "response_generation_failed"
    assert error.value.reason == "empty"


def test_gateway_rejects_non_text_generation():
    with pytest.raises(InvalidModelOutputError) as error:
        ModelGateway(StubProvider(response={"answer": "not text"})).generate("prompt")

    assert error.value.reason == "non_text"


def test_gateway_rejects_malformed_json_when_requested():
    with pytest.raises(InvalidModelOutputError) as error:
        ModelGateway(StubProvider(response='{"tasks":')).generate(
            "prompt",
            response_format="json",
        )

    assert error.value.reason == "malformed_json"


def test_gateway_accepts_fenced_json_for_existing_planner_compatibility():
    result = ModelGateway(
        StubProvider(response='```json\n{"tasks": []}\n```')
    ).generate("prompt", response_format="json")

    assert result == '```json\n{"tasks": []}\n```'


def test_gateway_wraps_provider_failure_without_losing_internal_cause():
    provider_error = TimeoutError("private endpoint and credential detail")

    with pytest.raises(ModelProviderError) as error:
        ModelGateway(
            StubProvider(error=provider_error)
        ).generate("prompt")

    assert error.value.code == "provider_unavailable"
    assert error.value.diagnostic_type == "TimeoutError"
    assert error.value.__cause__ is provider_error
    assert "private endpoint" not in str(error.value)
