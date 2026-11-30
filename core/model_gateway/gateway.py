from core.contracts.capabilities import ModelProviderContract
from core.observability import classify_error, duration_ms, log_event, metrics, timed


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
        """Return provider token-budget facts when the provider supports them."""
        budgeter = getattr(self.provider, "prompt_budget", None)
        if not callable(budgeter):
            return None
        return budgeter(prompt, max_new_tokens=max_new_tokens)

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