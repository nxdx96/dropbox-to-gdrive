"""
Data models for the checkpoint database.

Defines the data structures used to track file migration state.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


class UploadStatus(Enum):
    """Status of a file's upload to Google Drive."""
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"

    @classmethod
    def from_string(cls, value: str) -> "UploadStatus":
        """Create status from string value."""
        try:
            return cls(value.lower())
        except ValueError:
            return cls.PENDING


@dataclass
class FileRecord:
    """
    Record of a file being migrated from Dropbox to Google Drive.

    Tracks all metadata needed for resumable migration and duplicate detection.
    """
    # Primary key
    id: int | None = None

    # Dropbox information
    dropbox_path: str = ""
    dropbox_id: str = ""
    dropbox_rev: str = ""
    dropbox_content_hash: str = ""
    dropbox_modified: datetime | None = None

    # File metadata
    file_name: str = ""
    file_size: int = 0
    mime_type: str = ""

    # Google Drive information
    google_drive_id: str = ""
    google_drive_parent_id: str = ""
    google_drive_path: str = ""

    # Upload state
    status: UploadStatus = UploadStatus.PENDING
    error_message: str = ""
    retry_count: int = 0

    # Resumable upload state
    upload_session_uri: str = ""
    bytes_uploaded: int = 0

    # Timestamps
    created_at: datetime = field(default_factory=datetime.utcnow)
    updated_at: datetime = field(default_factory=datetime.utcnow)
    completed_at: datetime | None = None

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary for database storage."""
        return {
            "id": self.id,
            "dropbox_path": self.dropbox_path,
            "dropbox_id": self.dropbox_id,
            "dropbox_rev": self.dropbox_rev,
            "dropbox_content_hash": self.dropbox_content_hash,
            "dropbox_modified": self.dropbox_modified.isoformat() if self.dropbox_modified else None,
            "file_name": self.file_name,
            "file_size": self.file_size,
            "mime_type": self.mime_type,
            "google_drive_id": self.google_drive_id,
            "google_drive_parent_id": self.google_drive_parent_id,
            "google_drive_path": self.google_drive_path,
            "status": self.status.value,
            "error_message": self.error_message,
            "retry_count": self.retry_count,
            "upload_session_uri": self.upload_session_uri,
            "bytes_uploaded": self.bytes_uploaded,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FileRecord":
        """Create from dictionary (database row)."""
        def parse_datetime(value: str | None) -> datetime | None:
            if not value:
                return None
            try:
                return datetime.fromisoformat(value)
            except (ValueError, TypeError):
                return None

        return cls(
            id=data.get("id"),
            dropbox_path=data.get("dropbox_path", ""),
            dropbox_id=data.get("dropbox_id", ""),
            dropbox_rev=data.get("dropbox_rev", ""),
            dropbox_content_hash=data.get("dropbox_content_hash", ""),
            dropbox_modified=parse_datetime(data.get("dropbox_modified")),
            file_name=data.get("file_name", ""),
            file_size=data.get("file_size", 0),
            mime_type=data.get("mime_type", ""),
            google_drive_id=data.get("google_drive_id", ""),
            google_drive_parent_id=data.get("google_drive_parent_id", ""),
            google_drive_path=data.get("google_drive_path", ""),
            status=UploadStatus.from_string(data.get("status", "pending")),
            error_message=data.get("error_message", ""),
            retry_count=data.get("retry_count", 0),
            upload_session_uri=data.get("upload_session_uri", ""),
            bytes_uploaded=data.get("bytes_uploaded", 0),
            created_at=parse_datetime(data.get("created_at")) or datetime.utcnow(),
            updated_at=parse_datetime(data.get("updated_at")) or datetime.utcnow(),
            completed_at=parse_datetime(data.get("completed_at")),
        )

    def is_complete(self) -> bool:
        """Check if the file has been successfully uploaded."""
        return self.status == UploadStatus.COMPLETED

    def is_pending(self) -> bool:
        """Check if the file is waiting to be processed."""
        return self.status == UploadStatus.PENDING

    def is_in_progress(self) -> bool:
        """Check if the file is currently being uploaded."""
        return self.status == UploadStatus.IN_PROGRESS

    def is_failed(self) -> bool:
        """Check if the file upload has failed."""
        return self.status == UploadStatus.FAILED

    def is_resumable(self) -> bool:
        """Check if this upload can be resumed."""
        return (
            self.status == UploadStatus.IN_PROGRESS and
            bool(self.upload_session_uri) and
            self.bytes_uploaded > 0
        )

    def mark_in_progress(self, session_uri: str = "") -> None:
        """Mark file as in progress."""
        self.status = UploadStatus.IN_PROGRESS
        self.updated_at = datetime.utcnow()
        if session_uri:
            self.upload_session_uri = session_uri

    def mark_completed(self, google_drive_id: str) -> None:
        """Mark file as successfully uploaded."""
        self.status = UploadStatus.COMPLETED
        self.google_drive_id = google_drive_id
        self.completed_at = datetime.utcnow()
        self.updated_at = datetime.utcnow()
        self.error_message = ""

    def mark_failed(self, error: str) -> None:
        """Mark file as failed."""
        self.status = UploadStatus.FAILED
        self.error_message = error
        self.retry_count += 1
        self.updated_at = datetime.utcnow()

    def mark_skipped(self, reason: str = "") -> None:
        """Mark file as skipped."""
        self.status = UploadStatus.SKIPPED
        self.error_message = reason
        self.updated_at = datetime.utcnow()

    def update_progress(self, bytes_uploaded: int) -> None:
        """Update upload progress."""
        self.bytes_uploaded = bytes_uploaded
        self.updated_at = datetime.utcnow()


@dataclass
class FolderRecord:
    """
    Record of a folder created in Google Drive.

    Used to cache folder IDs and avoid redundant API calls.
    """
    id: int | None = None
    dropbox_path: str = ""
    google_drive_id: str = ""
    google_drive_parent_id: str = ""
    created_at: datetime = field(default_factory=datetime.utcnow)

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary for database storage."""
        return {
            "id": self.id,
            "dropbox_path": self.dropbox_path,
            "google_drive_id": self.google_drive_id,
            "google_drive_parent_id": self.google_drive_parent_id,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FolderRecord":
        """Create from dictionary (database row)."""
        created_at = None
        if data.get("created_at"):
            try:
                created_at = datetime.fromisoformat(data["created_at"])
            except (ValueError, TypeError):
                pass

        return cls(
            id=data.get("id"),
            dropbox_path=data.get("dropbox_path", ""),
            google_drive_id=data.get("google_drive_id", ""),
            google_drive_parent_id=data.get("google_drive_parent_id", ""),
            created_at=created_at or datetime.utcnow(),
        )


@dataclass
class MigrationStats:
    """
    Statistics for the current migration session.
    """
    total_files: int = 0
    completed_files: int = 0
    skipped_files: int = 0
    failed_files: int = 0
    pending_files: int = 0
    in_progress_files: int = 0
    total_bytes: int = 0
    transferred_bytes: int = 0
    start_time: datetime | None = None
    end_time: datetime | None = None

    @property
    def progress_percentage(self) -> float:
        """Get progress as percentage."""
        if self.total_files == 0:
            return 0.0
        processed = self.completed_files + self.skipped_files + self.failed_files
        return (processed / self.total_files) * 100

    @property
    def success_rate(self) -> float:
        """Get success rate as percentage."""
        processed = self.completed_files + self.failed_files
        if processed == 0:
            return 100.0
        return (self.completed_files / processed) * 100

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary."""
        return {
            "total_files": self.total_files,
            "completed_files": self.completed_files,
            "skipped_files": self.skipped_files,
            "failed_files": self.failed_files,
            "pending_files": self.pending_files,
            "in_progress_files": self.in_progress_files,
            "total_bytes": self.total_bytes,
            "transferred_bytes": self.transferred_bytes,
            "progress_percentage": self.progress_percentage,
            "success_rate": self.success_rate,
        }
