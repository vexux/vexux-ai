"""Lazy CPU provider for a locally stored Llama GGUF model."""

from __future__ import annotations

import inspect
import os
import threading
from pathlib import Path
from typing import Any, Mapping


_DEFAULT_MODEL_PATH = (
    Path(__file__).resolve().parents[2]
    / "models"
    / "gguf"
    / "Qwen3-1.7B-Q4_K_M.gguf"
)


class PromptContextLimitError(RuntimeError):
    """Raised when a fully rendered chat prompt cannot fit its context budget."""

    code = "context_window_exceeded"

    def __init__(
        self,
        *,
        prompt_tokens: int,
        output_tokens: int,
        context_window: int,
    ) -> None:
        self.prompt_tokens = prompt_tokens
        self.output_tokens = output_tokens
        self.context_window = context_window
        super().__init__(
            "Prompt context limit exceeded: the rendered chat prompt uses "
            f"{prompt_tokens} tokens and reserves {output_tokens} output tokens, "
            f"exceeding the configured context window of {context_window}. "
            "Shorten the request or reduce non-critical retrieved reference "
            "context; investigation findings and evidence are not truncated."
        )


class PromptTokenCountError(RuntimeError):
    """Raised when llama.cpp cannot provide an exact rendered prompt count."""

    code = "exact_token_count_unavailable"

    def __init__(self, message: str, *, chat_format: str | None = None) -> None:
        self.provider = "llama_cpp"
        self.chat_format = chat_format
        super().__init__(message)


class LlamaCppProvider:
    """Run a local GGUF model through llama-cpp-python."""

    def __init__(
        self,
        model_path: str | os.PathLike[str] = _DEFAULT_MODEL_PATH,
        *,
        n_ctx: int = 2048,
        n_threads: int = 4,
        max_new_tokens: int = 256,
    ) -> None:
        self.model_path = Path(
            os.path.expandvars(os.fspath(model_path))
        ).expanduser()
        self.n_ctx = self._positive_int(n_ctx, "n_ctx", maximum=8192)
        self.n_threads = self._positive_int(
            n_threads, "n_threads", maximum=16
        )
        self.max_new_tokens = self._positive_int(
            max_new_tokens, "max_new_tokens", maximum=1024
        )
        if self.max_new_tokens >= self.n_ctx:
            raise ValueError(
                "max_new_tokens must be smaller than n_ctx to reserve prompt space."
            )
        self.model_name = self.model_path.name
        self._model: Any = None
        self._load_lock = threading.Lock()
        self._generation_lock = threading.Lock()

    @staticmethod
    def _positive_int(value: int, name: str, *, maximum: int) -> int:
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise ValueError(f"{name} must be a positive integer.")
        if value > maximum:
            raise ValueError(f"{name} must not exceed {maximum}.")
        return value

    @property
    def name(self) -> str:
        return "llama_cpp"

    @property
    def metadata(self) -> dict[str, str]:
        return {
            "provider": self.name,
            "model": self.model_name,
            "runtime_mode": "local",
        }

    def _get_model(self) -> Any:
        if self._model is not None:
            return self._model
        with self._load_lock:
            if self._model is not None:
                return self._model
            if not self.model_path.is_file():
                raise FileNotFoundError(
                    f"Local GGUF model file does not exist: {self.model_path}. "
                    "Set LLAMA_CPP_MODEL_PATH to an approved local GGUF file."
                )
            try:
                from llama_cpp import Llama
            except ImportError as exc:
                raise RuntimeError(
                    "The llama_cpp provider requires the optional "
                    "'llama-cpp-python' package in the active environment."
                ) from exc

            try:
                model = Llama(
                    model_path=str(self.model_path),
                    n_ctx=self.n_ctx,
                    n_threads=self.n_threads,
                    n_gpu_layers=0,
                    verbose=False,
                )
            except Exception as exc:
                raise RuntimeError(
                    f"Could not load local GGUF model '{self.model_path}'."
                ) from exc
            self._model = model
            return model

    @staticmethod
    def _chat_messages(prompt: str) -> list[dict[str, str]]:
        return [
            {
                "role": "system",
                "content": (
                    "Follow the user's instructions and provide a concise final "
                    "answer without exposing private reasoning."
                ),
            },
            {"role": "user", "content": prompt},
        ]

    def _prompt_budget(
        self,
        model: Any,
        messages: list[dict[str, str]],
        output_tokens: int,
    ) -> dict[str, int | bool]:
        chat_format = getattr(model, "chat_format", None)
        try:
            chat_handlers = getattr(model, "_chat_handlers", None) or {}
            handler = (
                getattr(model, "chat_handler", None)
                or chat_handlers.get(chat_format)
            )
            if handler is None:
                from llama_cpp import llama_chat_format

                handler = llama_chat_format.get_chat_completion_handler(chat_format)
            formatter = inspect.getclosurevars(handler).nonlocals.get(
                "chat_formatter"
            )
            if not callable(formatter):
                raise PromptTokenCountError(
                    "Exact token counting is unavailable for the local "
                    f"llama.cpp model '{self.model_name}': chat format "
                    f"'{chat_format}' does not expose a render-only formatter. "
                    "Use a GGUF with a supported embedded chat template or "
                    "configure a compatible llama-cpp-python chat handler; "
                    "generation was not attempted.",
                    chat_format=chat_format,
                )
            formatted = formatter(messages=messages)
            rendered_prompt = formatted.prompt
            added_special = formatted.added_special
            if not isinstance(rendered_prompt, str) or not isinstance(
                added_special, bool
            ):
                raise TypeError(
                    "the chat formatter did not return a text prompt and "
                    "boolean added_special flag"
                )
            tokenizer = getattr(model, "tokenize", None)
            if not callable(tokenizer):
                raise PromptTokenCountError(
                    "Exact token counting is unavailable for the local "
                    f"llama.cpp model '{self.model_name}': its selected "
                    "llama-cpp-python runtime does not expose the native "
                    "tokenize API. Install a compatible llama-cpp-python "
                    "runtime; generation was not attempted.",
                    chat_format=chat_format,
                )
            prompt_tokens = len(
                tokenizer(
                    rendered_prompt.encode("utf-8"),
                    add_bos=not added_special,
                    special=True,
                )
            )
        except PromptTokenCountError:
            raise
        except Exception as exc:
            raise PromptTokenCountError(
                "Exact token counting failed for the local llama.cpp model "
                f"'{self.model_name}' with chat format '{chat_format}': "
                f"{type(exc).__name__}: {exc}. Check that the GGUF chat "
                "template and llama-cpp-python runtime are compatible; "
                "generation was not attempted.",
                chat_format=chat_format,
            ) from exc

        return {
            "prompt_tokens": prompt_tokens,
            "output_tokens": output_tokens,
            "context_window": self.n_ctx,
            "fits": prompt_tokens + output_tokens <= self.n_ctx,
        }

    def prompt_budget(
        self,
        prompt: str,
        *,
        max_new_tokens: int | None = None,
    ) -> dict[str, int | bool]:
        """Measure the exact chat-template prompt and reserve output tokens."""
        requested_tokens = (
            self.max_new_tokens
            if max_new_tokens is None
            else self._positive_int(
                max_new_tokens,
                "max_new_tokens",
                maximum=1_000_000,
            )
        )
        output_tokens = min(requested_tokens, self.max_new_tokens)
        model = self._get_model()
        with self._generation_lock:
            return self._prompt_budget(
                model,
                self._chat_messages(prompt),
                output_tokens,
            )

    def generate(
        self,
        prompt: str,
        response_format: str | None = None,
        **kwargs: Any,
    ) -> str:
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("prompt must be a non-empty string.")
        if response_format is not None and response_format != "json":
            raise ValueError(
                "LlamaCppProvider supports only the optional 'json' response format."
            )

        requested_tokens = kwargs.pop(
            "max_new_tokens",
            kwargs.pop("max_tokens", self.max_new_tokens),
        )
        requested_tokens = self._positive_int(
            requested_tokens,
            "max_new_tokens",
            maximum=1_000_000,
        )
        max_tokens = min(requested_tokens, self.max_new_tokens)

        if response_format == "json":
            prompt = (
                f"{prompt}\n\n"
                "Respond with valid JSON only. Do not include Markdown or commentary."
            )

        messages = self._chat_messages(prompt)
        generation_options = dict(kwargs)
        do_sample = generation_options.pop("do_sample", False)
        if not isinstance(do_sample, bool):
            raise ValueError("do_sample must be a boolean.")
        generation_options["max_tokens"] = max_tokens
        generation_options.setdefault(
            "temperature",
            0.7 if do_sample else 0.0,
        )
        generation_options.setdefault("top_p", 1.0)

        try:
            model = self._get_model()
            with self._generation_lock:
                budget = self._prompt_budget(model, messages, max_tokens)
                if not budget["fits"]:
                    raise PromptContextLimitError(
                        prompt_tokens=int(budget["prompt_tokens"]),
                        output_tokens=max_tokens,
                        context_window=self.n_ctx,
                    )
                response = model.create_chat_completion(
                    messages=messages,
                    **generation_options,
                )
        except (FileNotFoundError, PromptContextLimitError, RuntimeError):
            raise
        except Exception as exc:
            raise RuntimeError(
                f"Local Llama GGUF generation failed for '{self.model_path}'."
            ) from exc

        try:
            if isinstance(response, Mapping):
                content = response["choices"][0]["message"]["content"]
            else:
                content = response.choices[0].message.content
        except (AttributeError, IndexError, KeyError, TypeError) as exc:
            raise RuntimeError(
                "llama-cpp-python returned an invalid chat completion response."
            ) from exc
        if not isinstance(content, str):
            raise RuntimeError(
                "llama-cpp-python returned a non-text chat completion."
            )
        if "</think>" in content:
            content = content.rsplit("</think>", maxsplit=1)[-1]
        elif "<think>" in content:
            raise RuntimeError(
                "Qwen3 returned an incomplete thinking block without final "
                "assistant text. Increase the output limit only after "
                "evaluating local memory and latency."
            )
        final_text = content.strip()
        if not final_text:
            raise RuntimeError(
                "llama-cpp-python returned no final assistant text."
            )
        return final_text
