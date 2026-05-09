"""
SQLite checkpoint database for tracking migration progress.

Provides durable state storage for resumable migrations,
supporting crash recovery and duplicate detection.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterator, Generator

from .models import FileRecord, FolderRecord, MigrationStats, UploadStatus
from ..utils.exceptions import CheckpointError

logger = logging.getLogger(__name__)


# SQLite schema version for migrations
SCHEMA_VERSION = 1

# Schema DDL
SCHEMA_SQL = """
-- Schema version tracking
CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

-- File records table
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dropbox_path TEXT NOT NULL UNIQUE,
    dropbox_id TEXT NOT NULL,
    dropbox_rev TEXT,
    dropbox_content_hash TEXT,
    dropbox_modified TEXT,
    file_name TEXT NOT NULL,
    file_size INTEGER NOT NULL DEFAULT 0,
    mime_type TEXT,
    google_drive_id TEXT,
    google_drive_parent_id TEXT,
    google_drive_path TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    error_message TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    upload_session_uri TEXT,
    bytes_uploaded INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT
);

-- Folder records table (for caching)
CREATE TABLE IF NOT EXISTS folders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dropbox_path TEXT NOT NULL UNIQUE,
    google_drive_id TEXT NOT NULL,
    google_drive_parent_id TEXT,
    created_at TEXT NOT NULL
);

-- Migration metadata table
CREATE TABLE IF NOT EXISTS migration_metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Indexes for common queries
CREATE INDEX IF NOT EXISTS idx_files_status ON files(status);
CREATE INDEX IF NOT EXISTS idx_files_dropbox_id ON files(dropbox_id);
CREATE INDEX IF NOT EXISTS idx_files_dropbox_hash ON files(dropbox_content_hash);
CREATE INDEX IF NOT EXISTS idx_files_google_drive_id ON files(google_drive_id);
CREATE INDEX IF NOT EXISTS idx_folders_dropbox_path ON folders(dropbox_path);
CREATE INDEX IF NOT EXISTS idx_folders_google_drive_id ON folders(google_drive_id);
"""


class CheckpointDatabase:
    """
    SQLite database for tracking migration checkpoint state.

    Thread-safe implementation supporting concurrent access from multiple workers.
    """

    def __init__(self, db_path: Path | str) -> None:
        """
        Initialize the checkpoint database.

        Args:
            db_path: Path to the SQLite database file.
        """
        self.db_path = Path(db_path)
        self._local = threading.local()
        self._lock = threading.RLock()

        # Initialize database
        self._init_database()

    def _get_connection(self) -> sqlite3.Connection:
        """Get thread-local database connection."""
        if not hasattr(self._local, "connection") or self._local.connection is None:
            self._local.connection = sqlite3.connect(
                str(self.db_path),
                timeout=30.0,
                check_same_thread=False,
            )
            self._local.connection.row_factory = sqlite3.Row
            # Enable WAL mode for better concurrent access
            self._local.connection.execute("PRAGMA journal_mode=WAL")
            self._local.connection.execute("PRAGMA synchronous=NORMAL")
            self._local.connection.execute("PRAGMA foreign_keys=ON")
        return self._local.connection

    @contextmanager
    def _transaction(self) -> Generator[sqlite3.Cursor, None, None]:
        """Context manager for database transactions."""
        conn = self._get_connection()
        cursor = conn.cursor()
        try:
            yield cursor
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()

    def _init_database(self) -> None:
        """Initialize database schema."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

        try:
            with self._transaction() as cursor:
                # Create tables
                cursor.executescript(SCHEMA_SQL)

                # Check/update schema version
                cursor.execute(
                    "SELECT version FROM schema_version ORDER BY version DESC LIMIT 1"
                )
                row = cursor.fetchone()
                current_version = row["version"] if row else 0

                if current_version < SCHEMA_VERSION:
                    cursor.execute(
                        "INSERT OR REPLACE INTO schema_version (version, applied_at) VALUES (?, ?)",
                        (SCHEMA_VERSION, datetime.utcnow().isoformat()),
                    )
                    logger.info(f"Database schema initialized (version {SCHEMA_VERSION})")

        except sqlite3.Error as e:
            raise CheckpointError(f"Failed to initialize database: {e}", operation="init")

    def close(self) -> None:
        """Close the database connection."""
        if hasattr(self._local, "connection") and self._local.connection:
            self._local.connection.close()
            self._local.connection = None

    # File operations
    def add_file(self, record: FileRecord) -> FileRecord:
        """
        Add a new file record to the database.

        Args:
            record: File record to add.

        Returns:
            File record with assigned ID.
        """
        now = datetime.utcnow().isoformat()
        record.created_at = datetime.utcnow()
        record.updated_at = datetime.utcnow()

        with self._lock:
            try:
                with self._transaction() as cursor:
                    cursor.execute(
                        """
                        INSERT INTO files (
                            dropbox_path, dropbox_id, dropbox_rev, dropbox_content_hash,
                            dropbox_modified, file_name, file_size, mime_type,
                            google_drive_id, google_drive_parent_id, google_drive_path,
                            status, error_message, retry_count, upload_session_uri,
                            bytes_uploaded, created_at, updated_at, completed_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            record.dropbox_path,
                            record.dropbox_id,
                            record.dropbox_rev,
                            record.dropbox_content_hash,
                            record.dropbox_modified.isoformat() if record.dropbox_modified else None,
                            record.file_name,
                            record.file_size,
                            record.mime_type,
                            record.google_drive_id,
                            record.google_drive_parent_id,
                            record.google_drive_path,
                            record.status.value,
                            record.error_message,
                            record.retry_count,
                            record.upload_session_uri,
                            record.bytes_uploaded,
                            now,
                            now,
                            record.completed_at.isoformat() if record.completed_at else None,
                        ),
                    )
                    record.id = cursor.lastrowid
                    return record
            except sqlite3.IntegrityError:
                # Record already exists, fetch it
                return self.get_file_by_path(record.dropbox_path)  # type: ignore

    def update_file(self, record: FileRecord) -> None:
        """Update an existing file record."""
        record.updated_at = datetime.utcnow()

        with self._lock:
            try:
                with self._transaction() as cursor:
                    cursor.execute(
                        """
                        UPDATE files SET
                            dropbox_rev = ?,
                            dropbox_content_hash = ?,
                            google_drive_id = ?,
                            google_drive_parent_id = ?,
                            google_drive_path = ?,
                            status = ?,
                            error_message = ?,
                            retry_count = ?,
                            upload_session_uri = ?,
                            bytes_uploaded = ?,
                            updated_at = ?,
                            completed_at = ?
                        WHERE id = ?
                        """,
                        (
                            record.dropbox_rev,
                            record.dropbox_content_hash,
                            record.google_drive_id,
                            record.google_drive_parent_id,
                            record.google_drive_path,
                            record.status.value,
                            record.error_message,
                            record.retry_count,
                            record.upload_session_uri,
                            record.bytes_uploaded,
                            record.updated_at.isoformat(),
                            record.completed_at.isoformat() if record.completed_at else None,
                            record.id,
                        ),
                    )
            except sqlite3.Error as e:
                raise CheckpointError(f"Failed to update file record: {e}", operation="update_file")

    def get_file_by_path(self, dropbox_path: str) -> FileRecord | None:
        """Get file record by Dropbox path."""
        try:
            with self._transaction() as cursor:
                cursor.execute(
                    "SELECT * FROM files WHERE dropbox_path = ?",
                    (dropbox_path,),
                )
                row = cursor.fetchone()
                if row:
                    return FileRecord.from_dict(dict(row))
                return None
        except sqlite3.Error as e:
            raise CheckpointError(f"Failed to get file record: {e}", operation="get_file")

    def get_file_by_hash(self, content_hash: str) -> FileRecord | None:
        """Get completed file record by content hash (for duplicate detection)."""
        try:
            with self._transaction() as cursor:
                cursor.execute(
                    """
                    SELECT * FROM files
                    WHERE dropbox_content_hash = ? AND status = 'completed'
                    LIMIT 1
                    """,
                    (content_hash,),
                )
                row = cursor.fetchone()
                if row:
                    return FileRecord.from_dict(dict(row))
                return None
        except sqlite3.Error as e:
            raise CheckpointError(f"Failed to get file by hash: {e}", operation="get_file_by_hash")

    def get_pending_files(self, limit: int = 100) -> list[FileRecord]:
        """Get pending files that need to be processed."""
        try:
            with self._transaction() as cursor:
                cursor.execute(
                    """
                    SELECT * FROM files
                    WHERE status IN ('pending', 'in_progress')
                    ORDER BY id ASC
                    LIMIT ?
                    """,
                    (limit,),
                )
                return [FileRecord.from_dict(dict(row)) for row in cursor.fetchall()]
        except sqlite3.Error as e:
            raise CheckpointError(f"Failed to get pending files: {e}", operation="get_pending")

    def get_failed_files(self, max_retries: int = 5) -> list[FileRecord]:
        """Get failed files that can be retried."""
        try:
            with self._transaction() as cursor:
                cursor.execute(
                    """
                    SELECT * FROM files
                    WHERE status = 'failed' AND retry_count < ?
                    ORDER BY retry_count ASC, id ASC
                    """,
                    (max_retries,),
                )
                return [FileRecord.from_dict(dict(row)) for row in cursor.fetchall()]
        except sqlite3.Error as e:
            raise CheckpointError(f"Failed to get failed files: {e}", operation="get_failed")

    def iterate_all_files(self, batch_size: int = 1000) -> Iterator[FileRecord]:
        """Iterate over all file records in batches."""
        offset = 0
        while True:
            try:
                with self._transaction() as cursor:
                    cursor.execute(
                        "SELECT * FROM files ORDER BY id LIMIT ? OFFSET ?",
                        (batch_size, offset),
                    )
                    rows = cursor.fetchall()
                    if not rows:
                        break
                    for row in rows:
                        yield FileRecord.from_dict(dict(row))
                    offset += len(rows)
            except sqlite3.Error as e:
                raise CheckpointError(f"Failed to iterate files: {e}", operation="iterate_files")

    def file_exists(self, dropbox_path: str) -> bool:
        """Check if a file record exists."""
        try:
            with self._transaction() as cursor:
                cursor.execute(
                    "SELECT 1 FROM files WHERE dropbox_path = ?",
                    (dropbox_path,),
                )
                return cursor.fetchone() is not None
        except sqlite3.Error as e:
            raise CheckpointError(f"Failed to check file existence: {e}", operation="file_exists")

    def is_file_completed(self, dropbox_path: str) -> bool:
        """Check if a file has been successfully uploaded."""
        try:
            with self._transaction() as cursor:
                cursor.execute(
                    "SELECT 1 FROM files WHERE dropbox_path = ? AND status = 'completed'",
                    (dropbox_path,),
                )
                return cursor.fetchone() is not None
        except sqlite3.Error as e:
            raise CheckpointError(f"Failed to check completion status: {e}", operation="is_completed")

    # Folder operations
    def add_folder(self, record: FolderRecord) -> FolderRecord:
        """Add a folder record."""
        with self._lock:
            try:
                with self._transaction() as cursor:
                    cursor.execute(
                        """
                        INSERT OR REPLACE INTO folders (
                            dropbox_path, google_drive_id, google_drive_parent_id, created_at
                        ) VALUES (?, ?, ?, ?)
                        """,
                        (
                            record.dropbox_path,
                            record.google_drive_id,
                            record.google_drive_parent_id,
                            datetime.utcnow().isoformat(),
                        ),
                    )
                    record.id = cursor.lastrowid
                    return record
            except sqlite3.Error as e:
                raise CheckpointError(f"Failed to add folder: {e}", operation="add_folder")

    def get_folder(self, dropbox_path: str) -> FolderRecord | None:
        """Get folder record by Dropbox path."""
        try:
            with self._transaction() as cursor:
                cursor.execute(
                    "SELECT * FROM folders WHERE dropbox_path = ?",
                    (dropbox_path,),
                )
                row = cursor.fetchone()
                if row:
                    return FolderRecord.from_dict(dict(row))
                return None
        except sqlite3.Error as e:
            raise CheckpointError(f"Failed to get folder: {e}", operation="get_folder")

    def get_all_folders(self) -> dict[str, str]:
        """Get all folders as a path -> Google Drive ID mapping."""
        try:
            with self._transaction() as cursor:
                cursor.execute("SELECT dropbox_path, google_drive_id FROM folders")
                return {row["dropbox_path"]: row["google_drive_id"] for row in cursor.fetchall()}
        except sqlite3.Error as e:
            raise CheckpointError(f"Failed to get folders: {e}", operation="get_all_folders")

    # Statistics
    def get_stats(self) -> MigrationStats:
        """Get migration statistics."""
        try:
            with self._transaction() as cursor:
                stats = MigrationStats()

                # Total files
                cursor.execute("SELECT COUNT(*) as count FROM files")
                stats.total_files = cursor.fetchone()["count"]

                # Files by status
                cursor.execute(
                    """
                    SELECT status, COUNT(*) as count, SUM(file_size) as total_size
                    FROM files GROUP BY status
                    """
                )
                for row in cursor.fetchall():
                    status = row["status"]
                    count = row["count"]
                    if status == "completed":
                        stats.completed_files = count
                        stats.transferred_bytes = row["total_size"] or 0
                    elif status == "pending":
                        stats.pending_files = count
                    elif status == "in_progress":
                        stats.in_progress_files = count
                    elif status == "failed":
                        stats.failed_files = count
                    elif status == "skipped":
                        stats.skipped_files = count

                # Total bytes
                cursor.execute("SELECT SUM(file_size) as total FROM files")
                stats.total_bytes = cursor.fetchone()["total"] or 0

                return stats
        except sqlite3.Error as e:
            raise CheckpointError(f"Failed to get stats: {e}", operation="get_stats")

    # Metadata operations
    def set_metadata(self, key: str, value: str) -> None:
        """Set a metadata value."""
        with self._lock:
            try:
                with self._transaction() as cursor:
                    cursor.execute(
                        """
                        INSERT OR REPLACE INTO migration_metadata (key, value, updated_at)
                        VALUES (?, ?, ?)
                        """,
                        (key, value, datetime.utcnow().isoformat()),
                    )
            except sqlite3.Error as e:
                raise CheckpointError(f"Failed to set metadata: {e}", operation="set_metadata")

    def get_metadata(self, key: str) -> str | None:
        """Get a metadata value."""
        try:
            with self._transaction() as cursor:
                cursor.execute(
                    "SELECT value FROM migration_metadata WHERE key = ?",
                    (key,),
                )
                row = cursor.fetchone()
                return row["value"] if row else None
        except sqlite3.Error as e:
            raise CheckpointError(f"Failed to get metadata: {e}", operation="get_metadata")

    # Reset operations
    def reset_in_progress(self) -> int:
        """Reset all in-progress files to pending (for restart recovery)."""
        with self._lock:
            try:
                with self._transaction() as cursor:
                    cursor.execute(
                        """
                        UPDATE files SET status = 'pending', updated_at = ?
                        WHERE status = 'in_progress'
                        """,
                        (datetime.utcnow().isoformat(),),
                    )
                    return cursor.rowcount
            except sqlite3.Error as e:
                raise CheckpointError(f"Failed to reset in-progress: {e}", operation="reset")

    def reset_failed(self) -> int:
        """Reset all failed files to pending for retry."""
        with self._lock:
            try:
                with self._transaction() as cursor:
                    cursor.execute(
                        """
                        UPDATE files SET status = 'pending', updated_at = ?
                        WHERE status = 'failed'
                        """,
                        (datetime.utcnow().isoformat(),),
                    )
                    return cursor.rowcount
            except sqlite3.Error as e:
                raise CheckpointError(f"Failed to reset failed: {e}", operation="reset_failed")

    def vacuum(self) -> None:
        """Optimize database storage."""
        try:
            conn = self._get_connection()
            conn.execute("VACUUM")
            conn.execute("ANALYZE")
        except sqlite3.Error as e:
            logger.warning(f"Failed to vacuum database: {e}")
