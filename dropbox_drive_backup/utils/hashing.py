"""
File hashing utilities for integrity verification.

Supports SHA256 hashing and Dropbox's content hash algorithm.
"""

from __future__ import annotations

import hashlib
import logging
from typing import BinaryIO, Iterator

logger = logging.getLogger(__name__)

# Dropbox uses 4MB blocks for content hash
DROPBOX_BLOCK_SIZE = 4 * 1024 * 1024  # 4MB
DEFAULT_CHUNK_SIZE = 64 * 1024  # 64KB for reading


def compute_sha256(
    data: bytes | BinaryIO | Iterator[bytes],
    chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> str:
    """
    Compute SHA256 hash of data.

    Args:
        data: Bytes, file-like object, or iterator of chunks.
        chunk_size: Size of chunks when reading from file-like object.

    Returns:
        Hexadecimal SHA256 hash string.
    """
    hasher = hashlib.sha256()

    if isinstance(data, bytes):
        hasher.update(data)
    elif hasattr(data, "read"):
        # File-like object
        while True:
            chunk = data.read(chunk_size)
            if not chunk:
                break
            hasher.update(chunk)
    else:
        # Iterator of chunks
        for chunk in data:
            hasher.update(chunk)

    return hasher.hexdigest()


def compute_content_hash(
    data: bytes | BinaryIO | Iterator[bytes],
    chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> str:
    """
    Compute content hash (SHA256) for integrity verification.

    This is a simple SHA256 hash of the entire content.

    Args:
        data: Bytes, file-like object, or iterator of chunks.
        chunk_size: Size of chunks when reading from file-like object.

    Returns:
        Hexadecimal hash string.
    """
    return compute_sha256(data, chunk_size)


def compute_dropbox_content_hash(
    data: bytes | BinaryIO | Iterator[bytes],
    chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> str:
    """
    Compute Dropbox content hash.

    Dropbox uses a specific algorithm:
    1. Split file into 4MB blocks
    2. SHA256 hash each block
    3. Concatenate all block hashes
    4. SHA256 hash the concatenation

    This matches the content_hash field returned by Dropbox API.

    Args:
        data: Bytes, file-like object, or iterator of chunks.
        chunk_size: Size of chunks when reading.

    Returns:
        Hexadecimal Dropbox content hash string.
    """
    block_hashes: list[bytes] = []
    current_block = bytearray()

    def process_block() -> None:
        """Hash current block and add to list."""
        if current_block:
            block_hash = hashlib.sha256(bytes(current_block)).digest()
            block_hashes.append(block_hash)
            current_block.clear()

    if isinstance(data, bytes):
        # Process bytes directly
        for i in range(0, len(data), DROPBOX_BLOCK_SIZE):
            block = data[i:i + DROPBOX_BLOCK_SIZE]
            block_hashes.append(hashlib.sha256(block).digest())
    elif hasattr(data, "read"):
        # File-like object
        while True:
            chunk = data.read(chunk_size)
            if not chunk:
                break

            current_block.extend(chunk)

            # Check if we have a complete block
            while len(current_block) >= DROPBOX_BLOCK_SIZE:
                block = bytes(current_block[:DROPBOX_BLOCK_SIZE])
                block_hashes.append(hashlib.sha256(block).digest())
                current_block = current_block[DROPBOX_BLOCK_SIZE:]

        # Process final partial block
        if current_block:
            block_hashes.append(hashlib.sha256(bytes(current_block)).digest())
    else:
        # Iterator of chunks
        for chunk in data:
            current_block.extend(chunk)

            while len(current_block) >= DROPBOX_BLOCK_SIZE:
                block = bytes(current_block[:DROPBOX_BLOCK_SIZE])
                block_hashes.append(hashlib.sha256(block).digest())
                current_block = current_block[DROPBOX_BLOCK_SIZE:]

        if current_block:
            block_hashes.append(hashlib.sha256(bytes(current_block)).digest())

    # Concatenate all block hashes and compute final hash
    if not block_hashes:
        # Empty file
        return hashlib.sha256(b"").hexdigest()

    concatenated = b"".join(block_hashes)
    return hashlib.sha256(concatenated).hexdigest()


class StreamingHasher:
    """
    Streaming hasher that computes hash while data passes through.

    Useful for computing hash during download/upload operations.
    """

    def __init__(self, algorithm: str = "sha256") -> None:
        """
        Initialize streaming hasher.

        Args:
            algorithm: Hash algorithm to use (sha256, md5, etc.).
        """
        self.algorithm = algorithm
        self._hasher = hashlib.new(algorithm)
        self._size = 0

    def update(self, data: bytes) -> bytes:
        """
        Update hash with data and return the data unchanged.

        Args:
            data: Data to hash.

        Returns:
            The same data (pass-through).
        """
        self._hasher.update(data)
        self._size += len(data)
        return data

    def hexdigest(self) -> str:
        """
        Get hexadecimal hash digest.

        Returns:
            Hexadecimal hash string.
        """
        return self._hasher.hexdigest()

    def digest(self) -> bytes:
        """
        Get binary hash digest.

        Returns:
            Binary hash bytes.
        """
        return self._hasher.digest()

    @property
    def size(self) -> int:
        """Get total size of data processed."""
        return self._size

    def copy(self) -> "StreamingHasher":
        """Create a copy of this hasher with current state."""
        new_hasher = StreamingHasher(self.algorithm)
        new_hasher._hasher = self._hasher.copy()
        new_hasher._size = self._size
        return new_hasher


class DropboxStreamingHasher:
    """
    Streaming hasher that computes Dropbox content hash.

    Matches Dropbox's block-based hashing algorithm.
    """

    def __init__(self) -> None:
        """Initialize Dropbox streaming hasher."""
        self._block_hashes: list[bytes] = []
        self._current_block = bytearray()
        self._size = 0

    def update(self, data: bytes) -> bytes:
        """
        Update hash with data and return the data unchanged.

        Args:
            data: Data to hash.

        Returns:
            The same data (pass-through).
        """
        self._current_block.extend(data)
        self._size += len(data)

        # Process complete blocks
        while len(self._current_block) >= DROPBOX_BLOCK_SIZE:
            block = bytes(self._current_block[:DROPBOX_BLOCK_SIZE])
            self._block_hashes.append(hashlib.sha256(block).digest())
            self._current_block = self._current_block[DROPBOX_BLOCK_SIZE:]

        return data

    def hexdigest(self) -> str:
        """
        Get hexadecimal Dropbox content hash.

        Returns:
            Hexadecimal hash string.
        """
        # Include final partial block
        final_hashes = self._block_hashes.copy()
        if self._current_block:
            final_hashes.append(hashlib.sha256(bytes(self._current_block)).digest())

        if not final_hashes:
            return hashlib.sha256(b"").hexdigest()

        concatenated = b"".join(final_hashes)
        return hashlib.sha256(concatenated).hexdigest()

    @property
    def size(self) -> int:
        """Get total size of data processed."""
        return self._size


def verify_hash(
    data: bytes | BinaryIO,
    expected_hash: str,
    hash_type: str = "sha256",
) -> bool:
    """
    Verify data against expected hash.

    Args:
        data: Data to verify.
        expected_hash: Expected hash value.
        hash_type: Type of hash (sha256, dropbox, md5).

    Returns:
        True if hash matches.
    """
    if hash_type == "dropbox":
        actual_hash = compute_dropbox_content_hash(data)
    elif hash_type == "sha256":
        actual_hash = compute_sha256(data)
    else:
        if isinstance(data, bytes):
            actual_hash = hashlib.new(hash_type, data).hexdigest()
        else:
            hasher = hashlib.new(hash_type)
            while True:
                chunk = data.read(DEFAULT_CHUNK_SIZE)
                if not chunk:
                    break
                hasher.update(chunk)
            actual_hash = hasher.hexdigest()

    return actual_hash.lower() == expected_hash.lower()
