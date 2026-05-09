"""
File filtering logic for migration.

Determines which files should be included in the migration based on
file type, size, and other criteria.
"""

from __future__ import annotations

import logging
import mimetypes
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Set

from ..config import MigrationConfig, DEFAULT_IMAGE_EXTENSIONS, DEFAULT_VIDEO_EXTENSIONS
from ..services.dropbox_service import DropboxFile

logger = logging.getLogger(__name__)


@dataclass
class FilterResult:
    """Result of filtering a file."""
    should_include: bool
    reason: str = ""

    def __bool__(self) -> bool:
        return self.should_include


class FileFilter:
    """
    Filters files based on configured criteria.

    Supports filtering by:
    - File extension (images, videos)
    - File size (min/max)
    - MIME type
    - Custom patterns
    """

    def __init__(self, config: MigrationConfig) -> None:
        """
        Initialize the file filter.

        Args:
            config: Migration configuration with filter settings.
        """
        self.config = config

        # Normalize extensions to lowercase with leading dot
        self.image_extensions = self._normalize_extensions(config.image_extensions)
        self.video_extensions = self._normalize_extensions(config.video_extensions)
        self.all_extensions = self.image_extensions | self.video_extensions

        # MIME type mappings
        self.image_mime_prefixes = ("image/",)
        self.video_mime_prefixes = ("video/",)

        # Statistics
        self._stats = {
            "total_checked": 0,
            "included": 0,
            "excluded_extension": 0,
            "excluded_size_too_large": 0,
            "excluded_size_too_small": 0,
            "excluded_mime_type": 0,
        }

    def _normalize_extensions(self, extensions: Set[str]) -> Set[str]:
        """Normalize extensions to lowercase with leading dot."""
        normalized = set()
        for ext in extensions:
            ext = ext.lower()
            if not ext.startswith("."):
                ext = "." + ext
            normalized.add(ext)
        return normalized

    def should_include(self, file: DropboxFile) -> FilterResult:
        """
        Determine if a file should be included in the migration.

        Args:
            file: DropboxFile to check.

        Returns:
            FilterResult indicating whether to include and why.
        """
        self._stats["total_checked"] += 1

        # Check file extension
        ext_result = self._check_extension(file)
        if not ext_result:
            self._stats["excluded_extension"] += 1
            return ext_result

        # Check file size
        size_result = self._check_size(file)
        if not size_result:
            if "too large" in size_result.reason:
                self._stats["excluded_size_too_large"] += 1
            else:
                self._stats["excluded_size_too_small"] += 1
            return size_result

        # Check MIME type as secondary filter
        mime_result = self._check_mime_type(file)
        if not mime_result:
            self._stats["excluded_mime_type"] += 1
            return mime_result

        self._stats["included"] += 1
        return FilterResult(True, "File matches all criteria")

    def _check_extension(self, file: DropboxFile) -> FilterResult:
        """Check if file has an allowed extension."""
        path = PurePosixPath(file.path)
        extension = path.suffix.lower()

        if not extension:
            return FilterResult(False, "No file extension")

        if extension not in self.all_extensions:
            return FilterResult(
                False,
                f"Extension '{extension}' not in allowed list"
            )

        return FilterResult(True)

    def _check_size(self, file: DropboxFile) -> FilterResult:
        """Check if file size is within allowed range."""
        # Check maximum size
        if self.config.max_file_size > 0 and file.size > self.config.max_file_size:
            max_mb = self.config.max_file_size / (1024 * 1024)
            file_mb = file.size / (1024 * 1024)
            return FilterResult(
                False,
                f"File too large ({file_mb:.1f}MB > {max_mb:.1f}MB limit)"
            )

        # Check minimum size
        if self.config.min_file_size > 0 and file.size < self.config.min_file_size:
            return FilterResult(
                False,
                f"File too small ({file.size} bytes < {self.config.min_file_size} bytes)"
            )

        return FilterResult(True)

    def _check_mime_type(self, file: DropboxFile) -> FilterResult:
        """Check if file has an allowed MIME type."""
        mime_type = file.mime_type

        # If MIME type is not set, try to detect from extension
        if not mime_type or mime_type == "application/octet-stream":
            detected_mime, _ = mimetypes.guess_type(file.name)
            if detected_mime:
                mime_type = detected_mime

        # Allow if MIME type detection fails (rely on extension check)
        if not mime_type:
            return FilterResult(True, "MIME type unknown, allowing based on extension")

        # Check if it's an image or video MIME type
        if mime_type.startswith(self.image_mime_prefixes):
            return FilterResult(True, f"Image MIME type: {mime_type}")

        if mime_type.startswith(self.video_mime_prefixes):
            return FilterResult(True, f"Video MIME type: {mime_type}")

        # Special case for HEIC which may not be recognized
        path = PurePosixPath(file.path)
        if path.suffix.lower() in {".heic", ".heif"}:
            return FilterResult(True, "HEIC/HEIF file")

        # If extension is valid but MIME type doesn't match, still allow
        # (extension check is more reliable for our purposes)
        return FilterResult(True, f"MIME type {mime_type} allowed due to valid extension")

    def is_image(self, file: DropboxFile) -> bool:
        """Check if file is an image."""
        path = PurePosixPath(file.path)
        extension = path.suffix.lower()
        return extension in self.image_extensions

    def is_video(self, file: DropboxFile) -> bool:
        """Check if file is a video."""
        path = PurePosixPath(file.path)
        extension = path.suffix.lower()
        return extension in self.video_extensions

    def get_file_type(self, file: DropboxFile) -> str:
        """Get the type of file (image, video, or unknown)."""
        if self.is_image(file):
            return "image"
        elif self.is_video(file):
            return "video"
        else:
            return "unknown"

    def get_stats(self) -> dict[str, int]:
        """Get filtering statistics."""
        return self._stats.copy()

    def reset_stats(self) -> None:
        """Reset filtering statistics."""
        self._stats = {
            "total_checked": 0,
            "included": 0,
            "excluded_extension": 0,
            "excluded_size_too_large": 0,
            "excluded_size_too_small": 0,
            "excluded_mime_type": 0,
        }

    def log_stats(self) -> None:
        """Log filtering statistics."""
        stats = self._stats
        logger.info(
            f"Filter stats: {stats['included']}/{stats['total_checked']} files included "
            f"(excluded: {stats['excluded_extension']} extension, "
            f"{stats['excluded_size_too_large']} too large, "
            f"{stats['excluded_size_too_small']} too small)"
        )


def create_file_filter(config: MigrationConfig) -> FileFilter:
    """
    Factory function to create a file filter.

    Args:
        config: Migration configuration.

    Returns:
        Configured FileFilter instance.
    """
    return FileFilter(config)


# Utility functions for quick checks
def is_supported_extension(filename: str) -> bool:
    """Check if a filename has a supported extension."""
    path = PurePosixPath(filename)
    ext = path.suffix.lower()
    all_extensions = DEFAULT_IMAGE_EXTENSIONS | DEFAULT_VIDEO_EXTENSIONS
    return ext in all_extensions


def get_mime_type(filename: str) -> str:
    """Get MIME type for a filename."""
    mime_type, _ = mimetypes.guess_type(filename)
    return mime_type or "application/octet-stream"
