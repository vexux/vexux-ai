from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import threading
import time
from types import ModuleType
from types import SimpleNamespace

import pytest

from core.model_gateway.gateway import ModelGateway
from models.providers.llama_cpp import (
    LlamaCppProvider,
    PromptContextLimitError,
)


class MockLlama:
    def __init__(self, *, response=None, **kwargs):
        self.init_kwargs = kwargs
        self.response = response or {
            "choices": [{"message": {"content": "local response"}}]
        }
        self.calls = []
        self.chat_format = "mock"
        self.chat_handler = self._format_chat
        self._chat_handlers = {}

    @staticmethod
    def _format_chat(*, messages, **_kwargs):
        rendered = "".join(
            f"<{message['role']}>\n{message['content']}\n"
            for message in messages
        )
        return SimpleNamespace(
            prompt=f"{rendered}<assistant>\n",
            added_special=True,
        )

    @staticmethod
    def tokenize(text, *, add_bos=True, special=False):
        tokens = text.decode("utf-8").split()
        return (["<bos>"] if add_bos else []) + tokens

    def create_chat_completion(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


def install_llama_mock(monkeypatch, response=None, delay=0):
    module = ModuleType("llama_cpp")
    instances = []
    lock = threading.Lock()

    def create_model(**kwargs):
        if delay:
            time.sleep(delay)
        model = MockLlama(response=response, **kwargs)
        with lock:
            instances.append(model)
        return model

    module.Llama = create_model
    monkeypatch.setitem(sys.modules, "llama_cpp", module)
    return instances


def model_file(tmp_path: Path) -> Path:
    path = tmp_path / "Llama-3.2-3B-Instruct-Q4_K_M.gguf"
    path.write_bytes(b"mock gguf")
    return path


def test_llama_provider_loads_lazily_on_cpu_and_uses_bounded_deterministic_generation(
    monkeypatch, tmp_path
):
    instances = install_llama_mock(monkeypatch)
    provider = LlamaCppProvider(
        model_file(tmp_path),
        n_ctx=1024,
        n_threads=3,
        max_new_tokens=64,
    )
    assert instances == []

    assert provider.generate("Hello", max_new_tokens=128) == "local response"

    assert len(instances) == 1
    assert instances[0].init_kwargs == {
        "model_path": str(model_file(tmp_path)),
        "n_ctx": 1024,
        "n_threads": 3,
        "n_gpu_layers": 0,
        "verbose": False,
    }
    request = instances[0].calls[0]
    assert request["messages"] == [
        {
            "role": "system",
            "content": (
                "Follow the user's instructions and provide a concise final "
                "answer without exposing private reasoning."
            ),
        },
        {"role": "user", "content": "Hello"},
    ]
    assert request["max_tokens"] == 64
    assert request["temperature"] == 0.0
    assert request["top_p"] == 1.0
    assert "do_sample" not in request


def test_llama_provider_budget_counts_rendered_chat_prompt_and_reserves_output(
    monkeypatch, tmp_path
):
    instances = install_llama_mock(monkeypatch)
    provider = LlamaCppProvider(
        model_file(tmp_path),
        n_ctx=256,
        max_new_tokens=24,
    )

    budget = provider.prompt_budget("A short prompt", max_new_tokens=100)
    assert budget["prompt_tokens"] == len(
        instances[0].tokenize(
            instances[0]._format_chat(
                messages=provider._chat_messages("A short prompt")
            ).prompt.encode("utf-8"),
            add_bos=False,
            special=True,
        )
    )
    assert budget["output_tokens"] == 24
    assert budget["fits"] is True

    assert provider.generate("A short prompt", max_new_tokens=100) == "local response"
    assert instances[0].calls[0]["max_tokens"] == 24


def test_llama_provider_rejects_context_overflow_before_generation(
    monkeypatch, tmp_path
):
    instances = install_llama_mock(monkeypatch)
    provider = LlamaCppProvider(
        model_file(tmp_path),
        n_ctx=64,
        max_new_tokens=16,
    )

    with pytest.raises(PromptContextLimitError, match="Prompt context limit exceeded") as error:
        provider.generate("oversized " * 100)

    assert error.value.prompt_tokens > 0
    assert error.value.output_tokens == 16
    assert error.value.context_window == 64
    assert instances[0].calls == []


def test_llama_provider_rejects_configuration_with_no_prompt_reservation(
    tmp_path,
):
    with pytest.raises(ValueError, match="smaller than n_ctx"):
        LlamaCppProvider(model_file(tmp_path), n_ctx=16, max_new_tokens=16)


def test_llama_provider_defaults_to_qwen3_gguf_path():
    provider = LlamaCppProvider()

    assert provider.model_path.parts[-2:] == (
        "gguf",
        "Qwen3-1.7B-Q4_K_M.gguf",
    )


def test_llama_provider_validates_local_path_and_missing_dependency_without_fallback(
    monkeypatch, tmp_path
):
    provider = LlamaCppProvider(tmp_path / "missing.gguf")
    with pytest.raises(FileNotFoundError, match="Local GGUF model file does not exist"):
        provider.generate("Hello")

    model_path = model_file(tmp_path)
    monkeypatch.setitem(sys.modules, "llama_cpp", None)
    missing_package = LlamaCppProvider(model_path)
    with pytest.raises(RuntimeError, match="requires the optional 'llama-cpp-python'") as error:
        missing_package.generate("Hello")
    assert isinstance(error.value.__cause__, ImportError)
    assert missing_package.name == "llama_cpp"


def test_llama_provider_adds_json_guidance_and_maps_max_token_alias(
    monkeypatch, tmp_path
):
    instances = install_llama_mock(monkeypatch)
    provider = LlamaCppProvider(model_file(tmp_path), max_new_tokens=32)

    provider.generate("Give an object", response_format="json", max_tokens=8)

    request = instances[0].calls[0]
    assert "Respond with valid JSON only" in request["messages"][1]["content"]
    assert request["max_tokens"] == 8
    assert request["temperature"] == 0.0


def test_llama_provider_maps_sampling_and_removes_qwen_thinking_text(
    monkeypatch, tmp_path
):
    instances = install_llama_mock(
        monkeypatch,
        response={
            "choices": [
                {
                    "message": {
                        "content": "<think>private reasoning</think>final answer"
                    }
                }
            ]
        },
    )
    provider = LlamaCppProvider(model_file(tmp_path))

    assert provider.generate("Hello", do_sample=True) == "final answer"
    assert instances[0].calls[0]["temperature"] == 0.7
    assert "do_sample" not in instances[0].calls[0]


def test_llama_provider_rejects_incomplete_qwen_thinking_output(
    monkeypatch, tmp_path
):
    install_llama_mock(
        monkeypatch,
        response={
            "choices": [
                {"message": {"content": "<think>unfinished reasoning"}}
            ]
        },
    )
    provider = LlamaCppProvider(model_file(tmp_path))

    with pytest.raises(RuntimeError, match="incomplete thinking block"):
        provider.generate("Hello")


def test_llama_provider_surfaces_generation_errors_without_fallback(
    monkeypatch, tmp_path
):
    module = ModuleType("llama_cpp")

    class FailingLlama(MockLlama):

        def create_chat_completion(self, **_kwargs):
            raise OSError("local runtime failed")

    module.Llama = FailingLlama
    monkeypatch.setitem(sys.modules, "llama_cpp", module)
    provider = LlamaCppProvider(model_file(tmp_path))

    with pytest.raises(RuntimeError, match="generation failed") as error:
        provider.generate("Hello")

    assert isinstance(error.value.__cause__, OSError)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"n_ctx": 0}, "n_ctx must be a positive integer"),
        ({"n_threads": -1}, "n_threads must be a positive integer"),
        ({"max_new_tokens": 0}, "max_new_tokens must be a positive integer"),
        ({"n_ctx": 9000}, "n_ctx must not exceed 8192"),
    ],
)
def test_llama_provider_rejects_invalid_generation_configuration(
    tmp_path, kwargs, message
):
    with pytest.raises(ValueError, match=message):
        LlamaCppProvider(model_file(tmp_path), **kwargs)


def test_llama_provider_rejects_invalid_prompts_and_output_limits(
    monkeypatch, tmp_path
):
    instances = install_llama_mock(monkeypatch)
    provider = LlamaCppProvider(model_file(tmp_path))

    with pytest.raises(ValueError, match="non-empty"):
        provider.generate(" ")
    with pytest.raises(ValueError, match="response format"):
        provider.generate("Hello", response_format="xml")
    with pytest.raises(ValueError, match="max_new_tokens must be a positive integer"):
        provider.generate("Hello", max_new_tokens=0)
    assert instances == []


def test_llama_provider_lazy_loading_is_thread_safe(monkeypatch, tmp_path):
    instances = install_llama_mock(monkeypatch, delay=0.03)
    provider = LlamaCppProvider(model_file(tmp_path))

    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(provider.generate, ["Hello"] * 8))

    assert results == ["local response"] * 8
    assert len(instances) == 1
    assert len(instances[0].calls) == 8


def test_llama_provider_gateway_metadata_does_not_expose_full_path(tmp_path):
    path = model_file(tmp_path)
    provider = LlamaCppProvider(path)
    gateway = ModelGateway(provider)

    assert gateway.provider_metadata() == {
        "provider": "llama_cpp",
        "model": path.name,
        "runtime_mode": "local",
    }
    assert str(tmp_path) not in str(gateway.provider_metadata())


def test_llama_provider_integrates_with_model_gateway(
    monkeypatch, tmp_path
):
    instances = install_llama_mock(monkeypatch)
    gateway = ModelGateway(LlamaCppProvider(model_file(tmp_path)))

    budget = gateway.prompt_budget("Gateway prompt", max_new_tokens=12)
    assert gateway.generate("Gateway prompt") == "local response"
    assert budget is not None
    assert budget["output_tokens"] == 12
    assert budget["fits"] is True
    assert instances[0].calls[0]["messages"][1]["content"] == "Gateway prompt"
