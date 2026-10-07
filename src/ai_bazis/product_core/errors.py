"""Errors are distinct from a successful search with no matches."""
from dataclasses import asdict, dataclass
from typing import Literal

ErrorCode = Literal["source_unavailable", "invalid_query", "tool_error", "partial_data", "permission_denied"]


@dataclass(frozen=True)
class ImportIssue:
    source_row: int | None
    field: str
    reason: str
    related_row: int | None = None


class CoreError(Exception):
    def __init__(self, code: ErrorCode, message: str, *, issues: tuple[ImportIssue, ...] = (), source_file: str | None = None):
        super().__init__(message)
        self.code = code
        self.issues = issues
        self.source_file = source_file

    def to_dict(self) -> dict:
        return {"error": self.code, "message": str(self), "source_file": self.source_file,
                "issues": [asdict(issue) for issue in self.issues]}
