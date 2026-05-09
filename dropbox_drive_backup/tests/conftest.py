"""
Shared pytest fixtures for dropbox_drive_backup tests.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Generator
from unittest.mock import Mock

import pytest

from dropbox_drive_backup.config import (
    AppConfig,
    DropboxConfig,
    GoogleDriveConfig,
    MigrationConfig,
)
from dropbox_drive_backup.database.checkpoint import CheckpointDatabase


@pytest.fixture
def temp_dir() -> Generator[Path, None, None]:
    """Create a temporary directory for test files."""
    with tempfile.TemporaryDirectory() as tmpdir:
        yield Path(tmpdir)


@pytest.fixture
def temp_db_path(temp_dir: Path) -> Path:
    """Create a temporary database path."""
    return temp_dir / "test_checkpoint.db"


@pytest.fixture
def checkpoint_db(temp_db_path: Path) -> Generator[CheckpointDatabase, None, None]:
    """Create a temporary checkpoint database."""
    db = CheckpointDatabase(temp_db_path)
    yield db
    db.close()


@pytest.fixture
def dropbox_config() -> DropboxConfig:
    """Create a test Dropbox configuration."""
    return DropboxConfig(
        app_key="test_app_key",
        app_secret="test_app_secret",
        access_token="test_access_token",
        refresh_token="test_refresh_token",
    )


@pytest.fixture
def google_drive_config(temp_dir: Path) -> GoogleDriveConfig:
    """Create a test Google Drive configuration."""
    # Create a dummy credentials file
    creds_file = temp_dir / "credentials.json"
    creds_file.write_text('{"installed": {"client_id": "test"}}')

    return GoogleDriveConfig(
        client_id="test_client_id",
        client_secret="test_client_secret",
        credentials_file=creds_file,
        token_file=temp_dir / "token.json",
    )


@pytest.fixture
def migration_config(temp_db_path: Path) -> MigrationConfig:
    """Create a test migration configuration."""
    return MigrationConfig(
        dropbox_root="/",
        google_drive_root_folder_name="Test Backup",
        max_workers=2,
        max_retries=2,
        database_path=temp_db_path,
        dry_run=False,
    )


@pytest.fixture
def app_config(
    dropbox_config: DropboxConfig,
    google_drive_config: GoogleDriveConfig,
    migration_config: MigrationConfig,
) -> AppConfig:
    """Create a complete test app configuration."""
    return AppConfig(
        dropbox=dropbox_config,
        google_drive=google_drive_config,
        migration=migration_config,
    )


@pytest.fixture
def mock_dropbox_client() -> Mock:
    """Create a mock Dropbox client."""
    mock = Mock()

    # Set up common method returns
    mock.users_get_current_account.return_value = Mock(
        email="test@example.com",
        name=Mock(display_name="Test User"),
        account_id="dbid:test123",
    )

    mock.users_get_space_usage.return_value = Mock(
        used=1000000,
        allocation=Mock(
            is_individual=Mock(return_value=True),
            get_individual=Mock(return_value=Mock(allocated=15000000000)),
        ),
    )

    return mock


@pytest.fixture
def mock_google_drive_service() -> Mock:
    """Create a mock Google Drive service."""
    mock = Mock()

    # Set up files().list() chain
    mock.files.return_value.list.return_value.execute.return_value = {
        "files": [],
        "nextPageToken": None,
    }

    # Set up files().create() chain
    mock.files.return_value.create.return_value.execute.return_value = {
        "id": "test_file_id",
        "name": "test_file.jpg",
        "mimeType": "image/jpeg",
    }

    # Set up about().get() chain
    mock.about.return_value.get.return_value.execute.return_value = {
        "user": {"emailAddress": "test@gmail.com"},
        "storageQuota": {
            "limit": "15000000000",
            "usage": "1000000",
        },
    }

    return mock


@pytest.fixture
def mock_google_credentials() -> Mock:
    """Create mock Google credentials."""
    mock = Mock()
    mock.valid = True
    mock.expired = False
    mock.refresh_token = "test_refresh_token"
    return mock


# Markers for slow tests
def pytest_configure(config):
    """Configure pytest markers."""
    config.addinivalue_line(
        "markers", "slow: marks tests as slow (deselect with '-m \"not slow\"')"
    )
    config.addinivalue_line(
        "markers", "integration: marks tests as integration tests"
    )
