"""
Tests for the hashing utilities module.
"""

from __future__ import annotations

import io

import pytest

from dropbox_drive_backup.utils.hashing import (
    compute_sha256,
    compute_content_hash,
    compute_dropbox_content_hash,
    StreamingHasher,
    DropboxStreamingHasher,
    verify_hash,
)


class TestComputeSha256:
    """Tests for SHA256 computation."""

    def test_hash_bytes(self) -> None:
        """Test hashing bytes."""
        data = b"Hello, World!"
        result = compute_sha256(data)
        # Known SHA256 hash for "Hello, World!"
        expected = "dffd6021bb2bd5b0af676290809ec3a53191dd81c7f70a4b28688a362182986f"
        assert result == expected

    def test_hash_empty_bytes(self) -> None:
        """Test hashing empty bytes."""
        result = compute_sha256(b"")
        # Known SHA256 hash for empty string
        expected = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        assert result == expected

    def test_hash_file_like_object(self) -> None:
        """Test hashing file-like object."""
        data = b"Test data for hashing"
        fh = io.BytesIO(data)
        result = compute_sha256(fh)

        # Compare with direct bytes hash
        expected = compute_sha256(data)
        assert result == expected

    def test_hash_iterator(self) -> None:
        """Test hashing iterator of chunks."""
        chunks = [b"Hello, ", b"World", b"!"]

        def chunk_iterator():
            yield from chunks

        result = compute_sha256(chunk_iterator())
        expected = compute_sha256(b"Hello, World!")
        assert result == expected


class TestComputeDropboxContentHash:
    """Tests for Dropbox content hash computation."""

    def test_small_file(self) -> None:
        """Test hash of file smaller than 4MB block."""
        data = b"Small file content"
        result = compute_dropbox_content_hash(data)
        assert len(result) == 64  # SHA256 hex is 64 chars

    def test_empty_file(self) -> None:
        """Test hash of empty file."""
        result = compute_dropbox_content_hash(b"")
        expected = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        assert result == expected

    def test_exactly_one_block(self) -> None:
        """Test hash of file exactly 4MB."""
        data = b"x" * (4 * 1024 * 1024)  # Exactly 4MB
        result = compute_dropbox_content_hash(data)
        assert len(result) == 64

    def test_multiple_blocks(self) -> None:
        """Test hash of file spanning multiple blocks."""
        # Create data larger than 4MB
        data = b"y" * (5 * 1024 * 1024)  # 5MB
        result = compute_dropbox_content_hash(data)
        assert len(result) == 64

    def test_file_like_object(self) -> None:
        """Test hashing file-like object."""
        data = b"Test content"
        fh = io.BytesIO(data)
        result = compute_dropbox_content_hash(fh)

        # Compare with direct bytes hash
        expected = compute_dropbox_content_hash(data)
        assert result == expected


class TestStreamingHasher:
    """Tests for StreamingHasher class."""

    def test_basic_usage(self) -> None:
        """Test basic streaming hash computation."""
        hasher = StreamingHasher()

        hasher.update(b"Hello, ")
        hasher.update(b"World!")

        result = hasher.hexdigest()
        expected = compute_sha256(b"Hello, World!")
        assert result == expected

    def test_passthrough(self) -> None:
        """Test that update returns data unchanged."""
        hasher = StreamingHasher()

        data = b"Test data"
        returned = hasher.update(data)
        assert returned == data

    def test_size_tracking(self) -> None:
        """Test that size is tracked correctly."""
        hasher = StreamingHasher()

        hasher.update(b"12345")
        hasher.update(b"67890")

        assert hasher.size == 10

    def test_copy(self) -> None:
        """Test copying hasher state."""
        hasher1 = StreamingHasher()
        hasher1.update(b"Part one")

        hasher2 = hasher1.copy()

        hasher1.update(b" - A")
        hasher2.update(b" - B")

        assert hasher1.hexdigest() == compute_sha256(b"Part one - A")
        assert hasher2.hexdigest() == compute_sha256(b"Part one - B")

    def test_different_algorithms(self) -> None:
        """Test using different hash algorithms."""
        md5_hasher = StreamingHasher(algorithm="md5")
        md5_hasher.update(b"Test")

        sha1_hasher = StreamingHasher(algorithm="sha1")
        sha1_hasher.update(b"Test")

        assert len(md5_hasher.hexdigest()) == 32  # MD5 is 32 hex chars
        assert len(sha1_hasher.hexdigest()) == 40  # SHA1 is 40 hex chars


class TestDropboxStreamingHasher:
    """Tests for DropboxStreamingHasher class."""

    def test_basic_usage(self) -> None:
        """Test basic streaming Dropbox hash computation."""
        hasher = DropboxStreamingHasher()

        data = b"Test content for Dropbox hashing"
        for chunk in [data[i:i + 10] for i in range(0, len(data), 10)]:
            hasher.update(chunk)

        result = hasher.hexdigest()
        expected = compute_dropbox_content_hash(data)
        assert result == expected

    def test_passthrough(self) -> None:
        """Test that update returns data unchanged."""
        hasher = DropboxStreamingHasher()

        data = b"Test data"
        returned = hasher.update(data)
        assert returned == data

    def test_size_tracking(self) -> None:
        """Test that size is tracked correctly."""
        hasher = DropboxStreamingHasher()

        hasher.update(b"12345")
        hasher.update(b"67890")

        assert hasher.size == 10

    def test_large_file_streaming(self) -> None:
        """Test streaming a file larger than block size."""
        hasher = DropboxStreamingHasher()

        # Create 5MB of data
        total_size = 5 * 1024 * 1024
        chunk_size = 256 * 1024  # 256KB chunks

        all_data = bytearray()
        for i in range(0, total_size, chunk_size):
            chunk = bytes([i % 256] * min(chunk_size, total_size - i))
            hasher.update(chunk)
            all_data.extend(chunk)

        result = hasher.hexdigest()
        expected = compute_dropbox_content_hash(bytes(all_data))
        assert result == expected


class TestVerifyHash:
    """Tests for hash verification."""

    def test_verify_sha256_success(self) -> None:
        """Test successful SHA256 verification."""
        data = b"Test data"
        expected_hash = compute_sha256(data)
        assert verify_hash(data, expected_hash, hash_type="sha256") is True

    def test_verify_sha256_failure(self) -> None:
        """Test failed SHA256 verification."""
        data = b"Test data"
        wrong_hash = "0" * 64
        assert verify_hash(data, wrong_hash, hash_type="sha256") is False

    def test_verify_dropbox_hash(self) -> None:
        """Test Dropbox hash verification."""
        data = b"Test data for Dropbox"
        expected_hash = compute_dropbox_content_hash(data)
        assert verify_hash(data, expected_hash, hash_type="dropbox") is True

    def test_verify_case_insensitive(self) -> None:
        """Test that hash comparison is case-insensitive."""
        data = b"Test"
        expected_hash = compute_sha256(data).upper()
        assert verify_hash(data, expected_hash, hash_type="sha256") is True

    def test_verify_with_file_object(self) -> None:
        """Test verification with file-like object."""
        data = b"File content"
        fh = io.BytesIO(data)
        expected_hash = compute_sha256(data)
        assert verify_hash(fh, expected_hash, hash_type="sha256") is True
