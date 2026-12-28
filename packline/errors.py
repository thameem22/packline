"""Expected failures. Each one maps to an HTTP status and a stable error code."""

from __future__ import annotations


class PacklineError(Exception):
    status_code = 400
    code = "bad_request"

    def __init__(self, message: str, details: list[str] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or []

    def __str__(self) -> str:
        if not self.details:
            return self.message
        return f"{self.message}: {'; '.join(self.details)}"


class NotFoundError(PacklineError):
    status_code = 404
    code = "not_found"


class ConflictError(PacklineError):
    status_code = 409
    code = "conflict"


class PackageTooLargeError(PacklineError):
    status_code = 413
    code = "package_too_large"


class SchemaError(PacklineError):
    status_code = 422
    code = "invalid_schema"


class SchemaMismatchError(PacklineError):
    status_code = 422
    code = "schema_mismatch"


class PackageError(PacklineError):
    status_code = 422
    code = "invalid_package"


class StepError(PacklineError):
    status_code = 422
    code = "step_failed"


class IntegrityCheckError(PacklineError):
    status_code = 422
    code = "integrity_check_failed"


class ExportError(PacklineError):
    status_code = 422
    code = "export_failed"
