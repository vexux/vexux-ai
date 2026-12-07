from types import SimpleNamespace

import pytest

from agent.response_synthesizer import ResponseSynthesisError, ResponseSynthesizer


class EmptyGateway:
    def generate(self, _prompt, **_kwargs):
        return " \n "


def test_synthesizer_rejects_empty_generation():
    synthesizer = ResponseSynthesizer(EmptyGateway())
    synthesizer._fit_retrieved_context = lambda *_args, **_kwargs: ("prompt", [])
    observations = [
        SimpleNamespace(success=True, output={"result": "first"}),
        SimpleNamespace(success=True, output={"result": "second"}),
    ]

    with pytest.raises(ResponseSynthesisError) as error:
        synthesizer.synthesize("Compare the results.", observations)

    assert error.value.code == "response_generation_failed"
    assert "empty or non-text" in str(error.value)
    assert synthesizer.timings_for_current_call()["response_generation"] >= 0
