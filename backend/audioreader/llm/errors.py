class LlmError(Exception):
    pass


class LlmConfigurationError(LlmError):
    pass


class LlmAuthenticationError(LlmError):
    pass


class LlmTimeoutError(LlmError):
    pass


class LlmSchemaViolationError(LlmError):
    pass


class LlmHttpError(LlmError):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(f"HTTP {status_code}: {message}")
        self.status_code = status_code
