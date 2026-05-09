"""
Tests for the file filter module.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from dropbox_drive_backup.config import MigrationConfig
from dropbox_drive_backup.migration.file_filter import (
    FileFilter,
    FilterResult,
    is_supported_extension,
    get_mime_type,
)
from dropbox_drive_backup.services.dropbox_service import DropboxFile


@pytest.fixture
def config() -> MigrationConfig:
    """Create a test configuration."""
    return MigrationConfig()


@pytest.fixture
def file_filter(config: MigrationConfig) -> FileFilter:
    """Create a file filter for testing."""
    return FileFilter(config)


def create_test_file(
    path: str,
    size: int = 1024,
    mime_type: str = "application/octet-stream",
) -> DropboxFile:
    """Create a test DropboxFile."""
    name = path.split("/")[-1]
    return DropboxFile(
        path=path,
        id=f"id:{path}",
        name=name,
        size=size,
        content_hash="hash123",
        rev="rev1",
        client_modified=datetime.now(),
        server_modified=datetime.now(),
        mime_type=mime_type,
    )


class TestFileFilter:
    """Tests for FileFilter class."""

    def test_include_jpg(self, file_filter: FileFilter) -> None:
        """Test that JPG files are included."""
        file = create_test_file("/photos/image.jpg", mime_type="image/jpeg")
        result = file_filter.should_include(file)
        assert result.should_include is True

    def test_include_jpeg(self, file_filter: FileFilter) -> None:
        """Test that JPEG files are included."""
        file = create_test_file("/photos/image.jpeg", mime_type="image/jpeg")
        result = file_filter.should_include(file)
        assert result.should_include is True

    def test_include_png(self, file_filter: FileFilter) -> None:
        """Test that PNG files are included."""
        file = create_test_file("/photos/image.png", mime_type="image/png")
        result = file_filter.should_include(file)
        assert result.should_include is True

    def test_include_gif(self, file_filter: FileFilter) -> None:
        """Test that GIF files are included."""
        file = create_test_file("/photos/animation.gif", mime_type="image/gif")
        result = file_filter.should_include(file)
        assert result.should_include is True

    def test_include_heic(self, file_filter: FileFilter) -> None:
        """Test that HEIC files are included."""
        file = create_test_file("/photos/iphone.heic")
        result = file_filter.should_include(file)
        assert result.should_include is True

    def test_include_heif(self, file_filter: FileFilter) -> None:
        """Test that HEIF files are included."""
        file = create_test_file("/photos/iphone.heif")
        result = file_filter.should_include(file)
        assert result.should_include is True

    def test_include_mp4(self, file_filter: FileFilter) -> None:
        """Test that MP4 files are included."""
        file = create_test_file("/videos/movie.mp4", mime_type="video/mp4")
        result = file_filter.should_include(file)
        assert result.should_include is True

    def test_include_mov(self, file_filter: FileFilter) -> None:
        """Test that MOV files are included."""
        file = create_test_file("/videos/clip.mov", mime_type="video/quicktime")
        result = file_filter.should_include(file)
        assert result.should_include is True

    def test_include_avi(self, file_filter: FileFilter) -> None:
        """Test that AVI files are included."""
        file = create_test_file("/videos/video.avi", mime_type="video/x-msvideo")
        result = file_filter.should_include(file)
        assert result.should_include is True

    def test_include_webm(self, file_filter: FileFilter) -> None:
        """Test that WEBM files are included."""
        file = create_test_file("/videos/clip.webm", mime_type="video/webm")
        result = file_filter.should_include(file)
        assert result.should_include is True

    def test_include_mkv(self, file_filter: FileFilter) -> None:
        """Test that MKV files are included."""
        file = create_test_file("/videos/movie.mkv")
        result = file_filter.should_include(file)
        assert result.should_include is True

    def test_exclude_pdf(self, file_filter: FileFilter) -> None:
        """Test that PDF files are excluded."""
        file = create_test_file("/docs/document.pdf", mime_type="application/pdf")
        result = file_filter.should_include(file)
        assert result.should_include is False

    def test_exclude_txt(self, file_filter: FileFilter) -> None:
        """Test that text files are excluded."""
        file = create_test_file("/docs/notes.txt", mime_type="text/plain")
        result = file_filter.should_include(file)
        assert result.should_include is False

    def test_exclude_doc(self, file_filter: FileFilter) -> None:
        """Test that Word documents are excluded."""
        file = create_test_file("/docs/report.docx")
        result = file_filter.should_include(file)
        assert result.should_include is False

    def test_exclude_no_extension(self, file_filter: FileFilter) -> None:
        """Test that files without extension are excluded."""
        file = create_test_file("/misc/noextension")
        result = file_filter.should_include(file)
        assert result.should_include is False

    def test_case_insensitive_extension(self, file_filter: FileFilter) -> None:
        """Test that extension matching is case-insensitive."""
        file = create_test_file("/photos/IMAGE.JPG")
        result = file_filter.should_include(file)
        assert result.should_include is True

        file = create_test_file("/photos/Video.MP4")
        result = file_filter.should_include(file)
        assert result.should_include is True

    def test_max_file_size(self) -> None:
        """Test maximum file size filter."""
        config = MigrationConfig(max_file_size=10 * 1024 * 1024)  # 10MB
        filter = FileFilter(config)

        small_file = create_test_file("/photos/small.jpg", size=5 * 1024 * 1024)
        result = filter.should_include(small_file)
        assert result.should_include is True

        large_file = create_test_file("/photos/large.jpg", size=20 * 1024 * 1024)
        result = filter.should_include(large_file)
        assert result.should_include is False
        assert "too large" in result.reason.lower()

    def test_min_file_size(self) -> None:
        """Test minimum file size filter."""
        config = MigrationConfig(min_file_size=1024)  # 1KB
        filter = FileFilter(config)

        normal_file = create_test_file("/photos/normal.jpg", size=5000)
        result = filter.should_include(normal_file)
        assert result.should_include is True

        tiny_file = create_test_file("/photos/tiny.jpg", size=100)
        result = filter.should_include(tiny_file)
        assert result.should_include is False
        assert "too small" in result.reason.lower()

    def test_is_image(self, file_filter: FileFilter) -> None:
        """Test image detection."""
        jpg = create_test_file("/photo.jpg")
        png = create_test_file("/image.png")
        mp4 = create_test_file("/video.mp4")

        assert file_filter.is_image(jpg) is True
        assert file_filter.is_image(png) is True
        assert file_filter.is_image(mp4) is False

    def test_is_video(self, file_filter: FileFilter) -> None:
        """Test video detection."""
        mp4 = create_test_file("/video.mp4")
        mov = create_test_file("/clip.mov")
        jpg = create_test_file("/photo.jpg")

        assert file_filter.is_video(mp4) is True
        assert file_filter.is_video(mov) is True
        assert file_filter.is_video(jpg) is False

    def test_get_file_type(self, file_filter: FileFilter) -> None:
        """Test file type detection."""
        jpg = create_test_file("/photo.jpg")
        mp4 = create_test_file("/video.mp4")
        txt = create_test_file("/doc.txt")

        assert file_filter.get_file_type(jpg) == "image"
        assert file_filter.get_file_type(mp4) == "video"
        assert file_filter.get_file_type(txt) == "unknown"

    def test_stats_tracking(self, file_filter: FileFilter) -> None:
        """Test filtering statistics."""
        files = [
            create_test_file("/photo1.jpg"),
            create_test_file("/photo2.png"),
            create_test_file("/doc.pdf"),
            create_test_file("/video.mp4"),
        ]

        for f in files:
            file_filter.should_include(f)

        stats = file_filter.get_stats()
        assert stats["total_checked"] == 4
        assert stats["included"] == 3
        assert stats["excluded_extension"] == 1

    def test_reset_stats(self, file_filter: FileFilter) -> None:
        """Test resetting statistics."""
        file_filter.should_include(create_test_file("/photo.jpg"))
        file_filter.reset_stats()

        stats = file_filter.get_stats()
        assert stats["total_checked"] == 0
        assert stats["included"] == 0

    def test_raw_image_formats(self, file_filter: FileFilter) -> None:
        """Test RAW image format support."""
        raw_formats = [".raw", ".cr2", ".nef", ".arw", ".dng", ".orf", ".rw2"]

        for ext in raw_formats:
            file = create_test_file(f"/photos/image{ext}")
            result = file_filter.should_include(file)
            assert result.should_include is True, f"Extension {ext} should be included"


class TestFilterResult:
    """Tests for FilterResult class."""

    def test_bool_conversion(self) -> None:
        """Test boolean conversion."""
        included = FilterResult(True, "File matches")
        excluded = FilterResult(False, "Extension not allowed")

        assert bool(included) is True
        assert bool(excluded) is False

    def test_default_reason(self) -> None:
        """Test default reason."""
        result = FilterResult(True)
        assert result.reason == ""


class TestUtilityFunctions:
    """Tests for utility functions."""

    def test_is_supported_extension(self) -> None:
        """Test extension support check."""
        assert is_supported_extension("photo.jpg") is True
        assert is_supported_extension("video.mp4") is True
        assert is_supported_extension("document.pdf") is False
        assert is_supported_extension("file.txt") is False

    def test_get_mime_type(self) -> None:
        """Test MIME type detection."""
        assert get_mime_type("photo.jpg") == "image/jpeg"
        assert get_mime_type("video.mp4") == "video/mp4"
        assert get_mime_type("unknown") == "application/octet-stream"
