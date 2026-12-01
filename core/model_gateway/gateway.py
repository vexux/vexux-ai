from collections.abc import Mapping

from core.contracts.capabilities import ModelProviderContract
from core.observability import classify_error, duration_ms, log_event, metrics, timed


class PromptBudgetUnavailableError(RuntimeError):
    """Raised when an exact provider prompt budget cannot be validated."""

    code = "exact_token_count_unavailable"

    def __init__(self, provider: str, model: str | None) -> None:
        self.provider = provider
        self.model = model
        identity = f"provider '{provider}'"
        if model:
            identity += f" (model '{model}')"
        super().__init__(
            f"Exact prompt token counting is unavailable for {identity}; "
            "generation was not attempted. Configure a provider with an exact "
            "rendered-chat tokenizer, or add an exact provider-specific "
            "prompt_budget implementation."
        )


class ModelGateway:

    def __init__(
        self,
        provider: ModelProviderContract,
    ):

        self.provider = provider

    def generate(
        self,
        prompt: str,
        **kwargs
    ) -> str:
        start = timed()
        provider_name = self.provider.name
        if callable(provider_name):
            provider_name = provider_name()
        try:
            result = self.provider.generate(prompt, **kwargs)
        except Exception as exc:
            metrics.increment("provider_failures")
            log_event(
                "model.generate.failed",
                provider=provider_name,
                status="failed",
                duration_ms=duration_ms(start),
                error_class=classify_error(exc),
            )
            raise
        log_event(
            "model.generate.completed",
            provider=provider_name,
            status="completed",
            duration_ms=duration_ms(start),
        )
        return result

    def prompt_budget(
        self,
        prompt: str,
        *,
        max_new_tokens: int,
    ) -> dict[str, int | bool] | None:
        """Return validated exact provider token-budget facts or fail closed."""
        budgeter = getattr(self.provider, "prompt_budget", None)
        if not callable(budgeter):
            budget = None
        else:
            budget = budgeter(prompt, max_new_tokens=max_new_tokens)

        metadata = self.provider_metadata()
        provider = metadata.get("provider", "unknown")
        model = metadata.get("model")
        if budget is None:
            raise PromptBudgetUnavailableError(provider, model)
        if not isinstance(budget, Mapping):
            raise PromptBudgetUnavailableError(provider, model)

        prompt_tokens = budget.get("prompt_tokens")
        output_tokens = budget.get("output_tokens")
        context_window = budget.get("context_window")
        fits = budget.get("fits")
        if (
            not isinstance(prompt_tokens, int)
            or isinstance(prompt_tokens, bool)
            or prompt_tokens < 0
            or not isinstance(output_tokens, int)
            or isinstance(output_tokens, bool)
            or output_tokens < 1
            or not isinstance(context_window, int)
            or isinstance(context_window, bool)
            or context_window < 1
            or not isinstance(fits, bool)
            or fits != (prompt_tokens + output_tokens <= context_window)
        ):
            raise PromptBudgetUnavailableError(provider, model)
        return {
            "prompt_tokens": prompt_tokens,
            "output_tokens": output_tokens,
            "context_window": context_window,
            "fits": fits,
        }

    def provider_metadata(self) -> dict[str, str]:
        """Return non-secret metadata for the active provider."""
        metadata = getattr(self.provider, "metadata", None)
        if isinstance(metadata, dict):
            allowed = {
                "provider",
                "model",
                "model_selection",
                "runtime_mode",
                "host",
                "adapter_path",
            }
            return {key: str(value) for key, value in metadata.items() if key in allowed}
        name = self.provider.name
        return {"provider": name() if callable(name) else name, "runtime_mode": "unknown"}