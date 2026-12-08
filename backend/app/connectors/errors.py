class ConnectorError(Exception):
    pass

class CryptoError(ConnectorError):
    pass

class ReauthRequired(ConnectorError):
    pass

class RateLimited(ConnectorError):

    def __init__(self, retry_after: float | None = None):
        super().__init__("rate limited by provider")
        self.retry_after = retry_after

class CursorExpired(ConnectorError):
    pass

class InvalidOAuthState(ConnectorError):
    pass

class UnknownProvider(ConnectorError):
    pass

class TokenExpired(ConnectorError):
    pass

class PollInProgress(ConnectorError):
    pass

class ConnectionRevoked(ConnectorError):
    pass

class ManagedByComposio(ConnectorError):
    pass

class Forbidden(ConnectorError):
    pass

class NotFound(ConnectorError):
    pass


class AccountAlreadyBound(ConnectorError):
    pass
