"""Exact context-budget behavior for deterministic test gateways."""


class ExactBudgetMixin:
    """Model the test double tokenizer as one token per UTF-8 byte."""

    def prompt_budget(self, prompt: str, *, max_new_tokens: int) -> dict[str, int | bool]:
        prompt_tokens = len(prompt.encode("utf-8"))
        context_window = 1_000_000
        return {
            "prompt_tokens": prompt_tokens,
            "output_tokens": max_new_tokens,
            "context_window": context_window,
            "fits": prompt_tokens + max_new_tokens <= context_window,
        }
