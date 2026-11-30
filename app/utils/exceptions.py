"""Domain exceptions. Each carries a machine-readable code and an HTTP status."""


class BankingError(Exception):
    http_status = 400
    code = "BANKING_ERROR"

    def __init__(self, message: str | None = None, code: str | None = None, http_status: int | None = None):
        super().__init__(message or self.__class__.__name__)
        self.message = message or "Request could not be processed"
        if code:
            self.code = code
        if http_status:
            self.http_status = http_status

    def to_dict(self) -> dict:
        return {"code": self.code, "message": self.message, "http_status": self.http_status}


class ValidationFailed(BankingError):
    http_status, code = 422, "VALIDATION_ERROR"


class AuthenticationFailed(BankingError):
    http_status, code = 401, "AUTHENTICATION_FAILED"


class AccessDenied(BankingError):
    http_status, code = 403, "ACCESS_DENIED"


class NotFound(BankingError):
    http_status, code = 404, "NOT_FOUND"


class Conflict(BankingError):
    http_status, code = 409, "CONFLICT"


class InsufficientFunds(BankingError):
    http_status, code = 422, "INSUFFICIENT_FUNDS"


class DatabaseError(BankingError):
    http_status, code = 503, "DATABASE_ERROR"

    def __init__(self, message: str | None = None):
        super().__init__(message or "A database error occurred. Please try again later.")
