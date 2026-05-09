"""
Custom exception hierarchy for Dropbox Drive Backup.

Provides structured exception handling with clear categorization
for different error types encountered during migration.
"""

from __future__ import annotations

from typing import Any


class DropboxDriveBackupError(Exception):
    """Base exception for all Dropbox Drive Backup errors."""

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}

    def __str__(self) -> str:
        if self.details:
            return f"{self.message} | Details: {self.details}"
        return self.message


class RetryableError(DropboxDriveBackupError):
    """Base exception for errors that can be retried."""

    def __init__(
        self,
        message: str,
        details: dict[str, Any] | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message, details)
        self.retry_after = retry_after


class AuthenticationError(DropboxDriveBackupError):
    """Raised when authentication fails."""

    def __init__(
        self,
        message: str,
        service: str = "unknown",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, details)
        self.service = service


class DropboxAuthenticationError(AuthenticationError):
    """Raised when Dropbox authentication fails."""

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message, service="dropbox", details=details)


class GoogleAuthenticationError(AuthenticationError):
    """Raised when Google Drive authentication fails."""

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message, service="google_drive", details=details)


class DropboxError(DropboxDriveBackupError):
    """Base exception for Dropbox API errors."""

    def __init__(
        self,
        message: str,
        error_code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, details)
        self.error_code = error_code


class DropboxApiError(RetryableError):
    """Raised for retryable Dropbox API errors."""

    def __init__(
        self,
        message: str,
        error_code: str | None = None,
        details: dict[str, Any] | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message, details, retry_after)
        self.error_code = error_code


class GoogleDriveError(DropboxDriveBackupError):
    """Base exception for Google Drive API errors."""

    def __init__(
        self,
        message: str,
        error_code: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, details)
        self.error_code = error_code


class GoogleDriveApiError(RetryableError):
    """Raised for retryable Google Drive API errors."""

    def __init__(
        self,
        message: str,
        error_code: int | None = None,
        details: dict[str, Any] | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message, details, retry_after)
        self.error_code = error_code


class RateLimitError(RetryableError):
    """Raised when API rate limits are hit."""

    def __init__(
        self,
        message: str,
        service: str,
        retry_after: float | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, details, retry_after)
        self.service = service


class QuotaExceededError(DropboxDriveBackupError):
    """Raised when storage quota is exceeded."""

    def __init__(
        self,
        message: str,
        service: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, details)
        self.service = service


class FileTooLargeError(DropboxDriveBackupError):
    """Raised when a file exceeds the configured maximum size."""

    def __init__(
        self,
        message: str,
        file_path: str,
        file_size: int,
        max_size: int,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, details)
        self.file_path = file_path
        self.file_size = file_size
        self.max_size = max_size


class FileNotFoundError(DropboxDriveBackupError):
    """Raised when a file is not found."""

    def __init__(
        self,
        message: str,
        file_path: str,
        service: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, details)
        self.file_path = file_path
        self.service = service


class CheckpointError(DropboxDriveBackupError):
    """Raised when checkpoint database operations fail."""

    def __init__(
        self,
        message: str,
        operation: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, details)
        self.operation = operation


class UploadError(RetryableError):
    """Raised when file upload fails."""

    def __init__(
        self,
        message: str,
        file_path: str,
        details: dict[str, Any] | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message, details, retry_after)
        self.file_path = file_path


class DownloadError(RetryableError):
    """Raised when file download fails."""

    def __init__(
        self,
        message: str,
        file_path: str,
        details: dict[str, Any] | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message, details, retry_after)
        self.file_path = file_path


class HashMismatchError(DropboxDriveBackupError):
    """Raised when file hash verification fails."""

    def __init__(
        self,
        message: str,
        file_path: str,
        expected_hash: str,
        actual_hash: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, details)
        self.file_path = file_path
        self.expected_hash = expected_hash
        self.actual_hash = actual_hash


class FolderCreationError(RetryableError):
    """Raised when folder creation fails."""

    def __init__(
        self,
        message: str,
        folder_path: str,
        details: dict[str, Any] | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message, details, retry_after)
        self.folder_path = folder_path


class MigrationError(DropboxDriveBackupError):
    """Raised for general migration operation errors."""

    def __init__(
        self,
        message: str,
        operation: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, details)
        self.operation = operation
