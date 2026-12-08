from __future__ import annotations


class AIError(Exception):

    retryable: bool = False

    def __init__(
        self,
        message: str,
        *,
        provider: str | None = None,
        model: str | None = None,
        correlation_id: str | None = None,
        retryable: bool | None = None,
        cause: Exception | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.provider = provider
        self.model = model
        self.correlation_id = correlation_id
        if retryable is not None:
            self.retryable = retryable
        self.cause = cause


class AIAuthenticationError(AIError):

    retryable = False


class AIRateLimitError(AIError):

    retryable = True

    def __init__(
        self,
        message: str,
        *,
        retry_after_seconds: float | None = None,
        provider: str | None = None,
        model: str | None = None,
        correlation_id: str | None = None,
    ) -> None:
        super().__init__(
            message,
            provider=provider,
            model=model,
            correlation_id=correlation_id,
            retryable=True,
        )
        self.retry_after_seconds = retry_after_seconds


class AITimeoutError(AIError):

    retryable = True


class AIProviderUnavailableError(AIError):

    retryable = True


class AIDisabledByPlatformError(AIError):

    retryable = False


class AIMalformedResponseError(AIError):

    retryable = False


class AIValidationError(AIError):

    retryable = False


class AIGuardrailBlockedError(AIError):

    retryable = False

    def __init__(
        self,
        message: str,
        *,
        rule_id: str | None = None,
        decision: str | None = None,
        layer: str = "input",
        correlation_id: str | None = None,
    ) -> None:
        super().__init__(message, correlation_id=correlation_id, retryable=False)
        self.rule_id = rule_id
        self.decision = decision
        self.layer = layer


class AIUsageLimitExceededError(AIError):

    retryable = False

    def __init__(
        self,
        message: str,
        *,
        tenant_id: str | None = None,
        current_spend_usd: str | None = None,
        limit_usd: str | None = None,
        correlation_id: str | None = None,
    ) -> None:
        super().__init__(message, correlation_id=correlation_id, retryable=False)
        self.tenant_id = tenant_id
        self.current_spend_usd = current_spend_usd
        self.limit_usd = limit_usd
