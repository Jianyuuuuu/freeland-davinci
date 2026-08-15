from dataclasses import dataclass
from typing import Any

from .errors import DavinciError, ErrorCode


@dataclass(frozen=True)
class Result:
    success: bool
    data: Any = None
    message: str | None = None
    error: dict | None = None

    @classmethod
    def ok(cls, data: Any = None, message: str | None = None) -> "Result":
        return cls(success=True, data=data, message=message)

    @classmethod
    def fail(
        cls,
        code: ErrorCode,
        message: str,
        details: dict | None = None,
    ) -> "Result":
        error = {"code": code.value, "message": message}
        if details:
            error["details"] = details
        return cls(success=False, error=error)

    @classmethod
    def from_exception(cls, exc: Exception) -> "Result":
        if isinstance(exc, DavinciError):
            return cls.fail(exc.code, exc.message, exc.details)
        return cls.fail(ErrorCode.UNKNOWN_ERROR, str(exc))

    def to_dict(self) -> dict:
        payload = {"success": self.success}
        if self.data is not None:
            payload["data"] = self.data
        if self.message is not None:
            payload["message"] = self.message
        if self.error is not None:
            payload["error"] = self.error
        return payload
