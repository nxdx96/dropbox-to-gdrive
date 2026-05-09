"""
Tests for the checkpoint database module.
"""

from __future__ import annotations

import tempfile
from datetime import datetime
from pathlib import Path

import pytest

from dropbox_drive_backup.database.checkpoint import CheckpointDatabase
from dropbox_drive_backup.database.models import FileRecord, FolderRecord, UploadStatus


@pytest.fixture
def temp_db() -> CheckpointDatabase:
    """Create a temporary database for testing."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = Path(f.name)

    db = CheckpointDatabase(db_path)
    yield db
    db.close()

    # Cleanup
    try:
        db_path.unlink()
    except Exception:
        pass


class TestCheckpointDatabase:
    """Tests for CheckpointDatabase."""

    def test_initialization(self, temp_db: CheckpointDatabase) -> None:
        """Test database initializes correctly."""
        assert temp_db.db_path.exists()

    def test_add_file(self, temp_db: CheckpointDatabase) -> None:
        """Test adding a file record."""
        record = FileRecord(
            dropbox_path="/test/file.jpg",
            dropbox_id="id:abc123",
            dropbox_rev="rev123",
            dropbox_content_hash="hash123",
            file_name="file.jpg",
            file_size=1024,
            mime_type="image/jpeg",
            status=UploadStatus.PENDING,
        )

        result = temp_db.add_file(record)

        assert result.id is not None
        assert result.dropbox_path == "/test/file.jpg"

    def test_get_file_by_path(self, temp_db: CheckpointDatabase) -> None:
        """Test retrieving a file by path."""
        record = FileRecord(
            dropbox_path="/test/photo.png",
            dropbox_id="id:def456",
            file_name="photo.png",
            file_size=2048,
        )
        temp_db.add_file(record)

        retrieved = temp_db.get_file_by_path("/test/photo.png")

        assert retrieved is not None
        assert retrieved.dropbox_id == "id:def456"
        assert retrieved.file_name == "photo.png"

    def test_get_file_by_path_not_found(self, temp_db: CheckpointDatabase) -> None:
        """Test retrieving a non-existent file."""
        result = temp_db.get_file_by_path("/nonexistent/path.jpg")
        assert result is None

    def test_update_file(self, temp_db: CheckpointDatabase) -> None:
        """Test updating a file record."""
        record = FileRecord(
            dropbox_path="/test/update.jpg",
            dropbox_id="id:update123",
            file_name="update.jpg",
            file_size=512,
            status=UploadStatus.PENDING,
        )
        record = temp_db.add_file(record)

        # Update status
        record.status = UploadStatus.COMPLETED
        record.google_drive_id = "gdrive:abc"
        temp_db.update_file(record)

        # Retrieve and verify
        retrieved = temp_db.get_file_by_path("/test/update.jpg")
        assert retrieved is not None
        assert retrieved.status == UploadStatus.COMPLETED
        assert retrieved.google_drive_id == "gdrive:abc"

    def test_get_pending_files(self, temp_db: CheckpointDatabase) -> None:
        """Test getting pending files."""
        # Add some files with different statuses
        for i, status in enumerate([
            UploadStatus.PENDING,
            UploadStatus.PENDING,
            UploadStatus.COMPLETED,
            UploadStatus.FAILED,
        ]):
            record = FileRecord(
                dropbox_path=f"/test/file{i}.jpg",
                dropbox_id=f"id:{i}",
                file_name=f"file{i}.jpg",
                file_size=100,
                status=status,
            )
            temp_db.add_file(record)

        pending = temp_db.get_pending_files()
        assert len(pending) == 2

    def test_get_failed_files(self, temp_db: CheckpointDatabase) -> None:
        """Test getting failed files for retry."""
        # Add failed files with different retry counts
        for i, retry_count in enumerate([0, 2, 5, 10]):
            record = FileRecord(
                dropbox_path=f"/test/failed{i}.jpg",
                dropbox_id=f"id:fail{i}",
                file_name=f"failed{i}.jpg",
                file_size=100,
                status=UploadStatus.FAILED,
                retry_count=retry_count,
            )
            temp_db.add_file(record)

        # Get failed with max 5 retries
        failed = temp_db.get_failed_files(max_retries=5)
        assert len(failed) == 2  # Only 0 and 2 retry counts

    def test_file_exists(self, temp_db: CheckpointDatabase) -> None:
        """Test checking file existence."""
        record = FileRecord(
            dropbox_path="/test/exists.jpg",
            dropbox_id="id:exists",
            file_name="exists.jpg",
            file_size=100,
        )
        temp_db.add_file(record)

        assert temp_db.file_exists("/test/exists.jpg") is True
        assert temp_db.file_exists("/test/notexists.jpg") is False

    def test_is_file_completed(self, temp_db: CheckpointDatabase) -> None:
        """Test checking if file is completed."""
        pending = FileRecord(
            dropbox_path="/test/pending.jpg",
            dropbox_id="id:pending",
            file_name="pending.jpg",
            file_size=100,
            status=UploadStatus.PENDING,
        )
        completed = FileRecord(
            dropbox_path="/test/completed.jpg",
            dropbox_id="id:completed",
            file_name="completed.jpg",
            file_size=100,
            status=UploadStatus.COMPLETED,
        )
        temp_db.add_file(pending)
        temp_db.add_file(completed)

        assert temp_db.is_file_completed("/test/pending.jpg") is False
        assert temp_db.is_file_completed("/test/completed.jpg") is True

    def test_add_folder(self, temp_db: CheckpointDatabase) -> None:
        """Test adding a folder record."""
        folder = FolderRecord(
            dropbox_path="/test/folder",
            google_drive_id="gdrive:folder123",
        )

        result = temp_db.add_folder(folder)

        assert result.id is not None

    def test_get_folder(self, temp_db: CheckpointDatabase) -> None:
        """Test retrieving a folder."""
        folder = FolderRecord(
            dropbox_path="/test/myfolder",
            google_drive_id="gdrive:myfolder",
        )
        temp_db.add_folder(folder)

        retrieved = temp_db.get_folder("/test/myfolder")
        assert retrieved is not None
        assert retrieved.google_drive_id == "gdrive:myfolder"

    def test_get_all_folders(self, temp_db: CheckpointDatabase) -> None:
        """Test getting all folders as cache."""
        for i in range(3):
            folder = FolderRecord(
                dropbox_path=f"/folder{i}",
                google_drive_id=f"gdrive:id{i}",
            )
            temp_db.add_folder(folder)

        cache = temp_db.get_all_folders()
        assert len(cache) == 3
        assert cache["/folder0"] == "gdrive:id0"

    def test_get_stats(self, temp_db: CheckpointDatabase) -> None:
        """Test getting migration statistics."""
        # Add files with various statuses
        statuses = [
            (UploadStatus.PENDING, 100),
            (UploadStatus.PENDING, 200),
            (UploadStatus.COMPLETED, 300),
            (UploadStatus.COMPLETED, 400),
            (UploadStatus.COMPLETED, 500),
            (UploadStatus.FAILED, 150),
            (UploadStatus.SKIPPED, 50),
        ]

        for i, (status, size) in enumerate(statuses):
            record = FileRecord(
                dropbox_path=f"/test/stat{i}.jpg",
                dropbox_id=f"id:stat{i}",
                file_name=f"stat{i}.jpg",
                file_size=size,
                status=status,
            )
            temp_db.add_file(record)

        stats = temp_db.get_stats()

        assert stats.total_files == 7
        assert stats.pending_files == 2
        assert stats.completed_files == 3
        assert stats.failed_files == 1
        assert stats.skipped_files == 1
        assert stats.transferred_bytes == 1200  # 300 + 400 + 500

    def test_reset_in_progress(self, temp_db: CheckpointDatabase) -> None:
        """Test resetting in-progress files to pending."""
        for i in range(3):
            record = FileRecord(
                dropbox_path=f"/test/inprog{i}.jpg",
                dropbox_id=f"id:inprog{i}",
                file_name=f"inprog{i}.jpg",
                file_size=100,
                status=UploadStatus.IN_PROGRESS,
            )
            temp_db.add_file(record)

        count = temp_db.reset_in_progress()
        assert count == 3

        # Verify all are now pending
        pending = temp_db.get_pending_files()
        assert len(pending) == 3

    def test_reset_failed(self, temp_db: CheckpointDatabase) -> None:
        """Test resetting failed files to pending."""
        for i in range(2):
            record = FileRecord(
                dropbox_path=f"/test/fail{i}.jpg",
                dropbox_id=f"id:fail{i}",
                file_name=f"fail{i}.jpg",
                file_size=100,
                status=UploadStatus.FAILED,
            )
            temp_db.add_file(record)

        count = temp_db.reset_failed()
        assert count == 2

    def test_get_file_by_hash(self, temp_db: CheckpointDatabase) -> None:
        """Test finding completed file by content hash."""
        record = FileRecord(
            dropbox_path="/test/hashfile.jpg",
            dropbox_id="id:hashfile",
            dropbox_content_hash="abc123hash",
            file_name="hashfile.jpg",
            file_size=100,
            status=UploadStatus.COMPLETED,
            google_drive_id="gdrive:uploaded",
        )
        temp_db.add_file(record)

        # Find by hash
        found = temp_db.get_file_by_hash("abc123hash")
        assert found is not None
        assert found.google_drive_id == "gdrive:uploaded"

        # Non-existent hash
        not_found = temp_db.get_file_by_hash("nonexistent")
        assert not_found is None

    def test_metadata_operations(self, temp_db: CheckpointDatabase) -> None:
        """Test metadata get/set operations."""
        temp_db.set_metadata("last_run", "2024-01-15T10:30:00")
        temp_db.set_metadata("version", "1.0.0")

        assert temp_db.get_metadata("last_run") == "2024-01-15T10:30:00"
        assert temp_db.get_metadata("version") == "1.0.0"
        assert temp_db.get_metadata("nonexistent") is None

        # Update existing
        temp_db.set_metadata("version", "1.0.1")
        assert temp_db.get_metadata("version") == "1.0.1"


class TestFileRecord:
    """Tests for FileRecord model."""

    def test_status_transitions(self) -> None:
        """Test status transition methods."""
        record = FileRecord(
            dropbox_path="/test.jpg",
            dropbox_id="id:test",
            file_name="test.jpg",
            file_size=100,
        )

        assert record.is_pending()

        record.mark_in_progress("session:123")
        assert record.is_in_progress()
        assert record.upload_session_uri == "session:123"

        record.mark_completed("gdrive:abc")
        assert record.is_complete()
        assert record.google_drive_id == "gdrive:abc"
        assert record.completed_at is not None

    def test_mark_failed(self) -> None:
        """Test marking file as failed."""
        record = FileRecord(
            dropbox_path="/test.jpg",
            dropbox_id="id:test",
            file_name="test.jpg",
            file_size=100,
        )

        record.mark_failed("Upload timeout")
        assert record.is_failed()
        assert record.error_message == "Upload timeout"
        assert record.retry_count == 1

        record.mark_failed("Connection error")
        assert record.retry_count == 2

    def test_to_dict_from_dict(self) -> None:
        """Test serialization and deserialization."""
        record = FileRecord(
            dropbox_path="/folder/test.jpg",
            dropbox_id="id:test123",
            dropbox_rev="rev456",
            dropbox_content_hash="hash789",
            dropbox_modified=datetime(2024, 1, 15, 10, 30, 0),
            file_name="test.jpg",
            file_size=1024,
            mime_type="image/jpeg",
            status=UploadStatus.COMPLETED,
            google_drive_id="gdrive:xyz",
        )

        data = record.to_dict()
        restored = FileRecord.from_dict(data)

        assert restored.dropbox_path == record.dropbox_path
        assert restored.dropbox_id == record.dropbox_id
        assert restored.file_size == record.file_size
        assert restored.status == record.status
        assert restored.google_drive_id == record.google_drive_id

    def test_is_resumable(self) -> None:
        """Test resumable upload detection."""
        record = FileRecord(
            dropbox_path="/test.jpg",
            dropbox_id="id:test",
            file_name="test.jpg",
            file_size=100,
            status=UploadStatus.IN_PROGRESS,
            upload_session_uri="session:abc",
            bytes_uploaded=50,
        )

        assert record.is_resumable() is True

        # Without session URI
        record.upload_session_uri = ""
        assert record.is_resumable() is False
