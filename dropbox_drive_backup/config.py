"""
Configuration management for Dropbox Drive Backup.

Handles loading configuration from environment variables and .env files.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Set

from dotenv import load_dotenv


# Supported file extensions for images and videos
DEFAULT_IMAGE_EXTENSIONS: Set[str] = {
    ".jpg", ".jpeg", ".png", ".gif", ".heic", ".heif",
    ".bmp", ".tiff", ".tif", ".webp", ".raw", ".cr2",
    ".nef", ".arw", ".dng", ".orf", ".rw2"
}

DEFAULT_VIDEO_EXTENSIONS: Set[str] = {
    ".mp4", ".mov", ".avi", ".webm", ".mkv", ".m4v",
    ".wmv", ".flv", ".3gp", ".mpeg", ".mpg", ".mts",
    ".m2ts", ".vob"
}


@dataclass
class DropboxConfig:
    """Dropbox API configuration."""
    app_key: str
    app_secret: str
    access_token: str | None = None
    refresh_token: str | None = None
    token_file: Path = field(default_factory=lambda: Path("dropbox_token.json"))

    @classmethod
    def from_env(cls) -> "DropboxConfig":
        """Create configuration from environment variables."""
        return cls(
            app_key=os.getenv("DROPBOX_APP_KEY", ""),
            app_secret=os.getenv("DROPBOX_APP_SECRET", ""),
            access_token=os.getenv("DROPBOX_ACCESS_TOKEN"),
            refresh_token=os.getenv("DROPBOX_REFRESH_TOKEN"),
            token_file=Path(os.getenv("DROPBOX_TOKEN_FILE", "dropbox_token.json")),
        )


@dataclass
class GoogleDriveConfig:
    """Google Drive API configuration."""
    client_id: str
    client_secret: str
    credentials_file: Path
    token_file: Path = field(default_factory=lambda: Path("google_token.json"))
    scopes: list[str] = field(default_factory=lambda: [
        "https://www.googleapis.com/auth/drive.file",
        "https://www.googleapis.com/auth/drive",
    ])

    @classmethod
    def from_env(cls) -> "GoogleDriveConfig":
        """Create configuration from environment variables."""
        return cls(
            client_id=os.getenv("GOOGLE_CLIENT_ID", ""),
            client_secret=os.getenv("GOOGLE_CLIENT_SECRET", ""),
            credentials_file=Path(os.getenv("GOOGLE_CREDENTIALS_FILE", "credentials.json")),
            token_file=Path(os.getenv("GOOGLE_TOKEN_FILE", "google_token.json")),
        )


@dataclass
class MigrationConfig:
    """Migration operation configuration."""
    dropbox_root: str = "/"
    google_drive_root_folder_id: str = "root"
    google_drive_root_folder_name: str = "Dropbox Backup"

    # File filtering
    image_extensions: Set[str] = field(default_factory=lambda: DEFAULT_IMAGE_EXTENSIONS.copy())
    video_extensions: Set[str] = field(default_factory=lambda: DEFAULT_VIDEO_EXTENSIONS.copy())

    # Size limits (bytes) - 0 means no limit
    max_file_size: int = 0  # No limit by default
    min_file_size: int = 0

    # Chunked upload threshold (5MB is Google's recommendation)
    chunk_size: int = 5 * 1024 * 1024  # 5MB chunks
    resumable_upload_threshold: int = 5 * 1024 * 1024  # Use resumable for files > 5MB

    # Concurrency
    max_workers: int = 4

    # Retry configuration
    max_retries: int = 5
    base_retry_delay: float = 1.0
    max_retry_delay: float = 60.0

    # Rate limiting
    requests_per_minute: int = 100

    # Modes
    dry_run: bool = False
    resume: bool = True
    verbose: bool = False

    # Database
    database_path: Path = field(default_factory=lambda: Path("checkpoint.db"))

    @classmethod
    def from_env(cls) -> "MigrationConfig":
        """Create configuration from environment variables."""
        max_file_size_str = os.getenv("MAX_FILE_SIZE_GB", "0")
        max_file_size = int(float(max_file_size_str) * 1024 * 1024 * 1024) if max_file_size_str != "0" else 0

        return cls(
            dropbox_root=os.getenv("DROPBOX_ROOT", "/"),
            google_drive_root_folder_name=os.getenv("GDRIVE_BACKUP_FOLDER", "Dropbox Backup"),
            max_file_size=max_file_size,
            max_workers=int(os.getenv("MAX_WORKERS", "4")),
            max_retries=int(os.getenv("MAX_RETRIES", "5")),
            database_path=Path(os.getenv("DATABASE_PATH", "checkpoint.db")),
            chunk_size=int(os.getenv("CHUNK_SIZE_MB", "5")) * 1024 * 1024,
        )


@dataclass
class AppConfig:
    """Main application configuration."""
    dropbox: DropboxConfig
    google_drive: GoogleDriveConfig
    migration: MigrationConfig
    log_level: str = "INFO"
    log_file: Path | None = None

    @classmethod
    def from_env(cls, env_file: Path | None = None) -> "AppConfig":
        """Load configuration from environment variables and optional .env file."""
        if env_file:
            load_dotenv(env_file)
        else:
            # Try to load from default locations
            for path in [Path(".env"), Path(".env.local")]:
                if path.exists():
                    load_dotenv(path)
                    break

        log_file = os.getenv("LOG_FILE")

        return cls(
            dropbox=DropboxConfig.from_env(),
            google_drive=GoogleDriveConfig.from_env(),
            migration=MigrationConfig.from_env(),
            log_level=os.getenv("LOG_LEVEL", "INFO"),
            log_file=Path(log_file) if log_file else None,
        )

    def validate(self) -> list[str]:
        """Validate configuration and return list of errors."""
        errors: list[str] = []

        # Dropbox validation
        if not self.dropbox.app_key:
            errors.append("DROPBOX_APP_KEY is required")
        if not self.dropbox.app_secret:
            errors.append("DROPBOX_APP_SECRET is required")

        # Google Drive validation
        if not self.google_drive.credentials_file.exists():
            errors.append(f"Google credentials file not found: {self.google_drive.credentials_file}")

        # Migration validation
        if self.migration.max_workers < 1:
            errors.append("MAX_WORKERS must be at least 1")
        if self.migration.max_workers > 10:
            errors.append("MAX_WORKERS should not exceed 10 to avoid rate limiting")

        return errors


def load_config(env_file: Path | None = None) -> AppConfig:
    """Load and return application configuration."""
    return AppConfig.from_env(env_file)
