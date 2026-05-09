"""
Dropbox service layer for file operations.

Provides high-level operations for listing and downloading files
from Dropbox with proper error handling and pagination.
"""

from __future__ import annotations

import logging
import mimetypes
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePosixPath
from typing import Iterator, Generator, BinaryIO

import dropbox
from dropbox import Dropbox
from dropbox.files import (
    FileMetadata,
    FolderMetadata,
    ListFolderResult,
    Metadata,
    WriteMode,
)
from dropbox.exceptions import ApiError, AuthError

from ..config import MigrationConfig
from ..utils.exceptions import (
    DropboxError,
    DropboxApiError,
    RateLimitError,
    DownloadError,
)
from ..utils.retry import RetryHandler
from ..utils.hashing import DropboxStreamingHasher

logger = logging.getLogger(__name__)


@dataclass
class DropboxFile:
    """Represents a file in Dropbox."""
    path: str
    id: str
    name: str
    size: int
    content_hash: str
    rev: str
    client_modified: datetime | None
    server_modified: datetime | None
    mime_type: str

    @classmethod
    def from_metadata(cls, metadata: FileMetadata) -> "DropboxFile":
        """Create from Dropbox FileMetadata."""
        # Guess MIME type from extension
        mime_type, _ = mimetypes.guess_type(metadata.name)

        return cls(
            path=metadata.path_display or metadata.path_lower,
            id=metadata.id,
            name=metadata.name,
            size=metadata.size,
            content_hash=metadata.content_hash,
            rev=metadata.rev,
            client_modified=metadata.client_modified,
            server_modified=metadata.server_modified,
            mime_type=mime_type or "application/octet-stream",
        )


@dataclass
class DropboxFolder:
    """Represents a folder in Dropbox."""
    path: str
    id: str
    name: str

    @classmethod
    def from_metadata(cls, metadata: FolderMetadata) -> "DropboxFolder":
        """Create from Dropbox FolderMetadata."""
        return cls(
            path=metadata.path_display or metadata.path_lower,
            id=metadata.id,
            name=metadata.name,
        )


class DropboxService:
    """
    Service layer for Dropbox operations.

    Provides methods for:
    - Listing files and folders recursively
    - Downloading file content
    - Streaming downloads to avoid memory issues
    """

    def __init__(
        self,
        client: Dropbox,
        config: MigrationConfig,
    ) -> None:
        """
        Initialize the Dropbox service.

        Args:
            client: Authenticated Dropbox client.
            config: Migration configuration.
        """
        self.client = client
        self.config = config
        self._retry_handler = RetryHandler(
            max_retries=config.max_retries,
            base_delay=config.base_retry_delay,
            max_delay=config.max_retry_delay,
        )

    def _handle_api_error(self, error: ApiError, operation: str) -> None:
        """Convert Dropbox API error to appropriate exception."""
        error_summary = str(error.error) if error.error else str(error)

        # Check for rate limiting
        if "too_many_requests" in error_summary.lower() or "rate" in error_summary.lower():
            # Extract retry-after if available
            retry_after = None
            if hasattr(error, "error") and hasattr(error.error, "retry_after"):
                retry_after = error.error.retry_after

            raise RateLimitError(
                f"Dropbox rate limit exceeded during {operation}",
                service="dropbox",
                retry_after=retry_after,
            )

        # Check for path errors
        if "path" in error_summary.lower():
            if "not_found" in error_summary.lower():
                raise DropboxError(
                    f"Path not found during {operation}: {error_summary}",
                    error_code="path_not_found",
                )

        # Generic retryable error
        raise DropboxApiError(
            f"Dropbox API error during {operation}: {error_summary}",
            error_code=getattr(error.error, "_tag", None) if error.error else None,
        )

    def list_folder(
        self,
        path: str = "",
        recursive: bool = True,
    ) -> Iterator[DropboxFile | DropboxFolder]:
        """
        List files and folders in a Dropbox path.

        Args:
            path: Dropbox path to list (empty string for root).
            recursive: Whether to list recursively.

        Yields:
            DropboxFile or DropboxFolder objects.
        """
        # Normalize path - Dropbox uses empty string for root
        if path == "/":
            path = ""

        logger.info(f"Listing Dropbox path: {path or '/'} (recursive={recursive})")

        try:
            # Initial listing
            result: ListFolderResult = self._retry_handler.execute(
                self.client.files_list_folder,
                path,
                recursive=recursive,
                include_media_info=True,
                include_deleted=False,
                include_has_explicit_shared_members=False,
                limit=2000,  # Max allowed
            )

            yield from self._process_entries(result.entries)

            # Continue with pagination
            while result.has_more:
                logger.debug(f"Fetching more entries (cursor continuation)...")
                result = self._retry_handler.execute(
                    self.client.files_list_folder_continue,
                    result.cursor,
                )
                yield from self._process_entries(result.entries)

        except AuthError as e:
            raise DropboxError(f"Authentication failed: {e}", error_code="auth_error")
        except ApiError as e:
            self._handle_api_error(e, "list_folder")

    def _process_entries(
        self,
        entries: list[Metadata],
    ) -> Iterator[DropboxFile | DropboxFolder]:
        """Process list of metadata entries."""
        for entry in entries:
            if isinstance(entry, FileMetadata):
                yield DropboxFile.from_metadata(entry)
            elif isinstance(entry, FolderMetadata):
                yield DropboxFolder.from_metadata(entry)

    def list_files_only(
        self,
        path: str = "",
        recursive: bool = True,
    ) -> Iterator[DropboxFile]:
        """
        List only files (not folders) in a Dropbox path.

        Args:
            path: Dropbox path to list.
            recursive: Whether to list recursively.

        Yields:
            DropboxFile objects.
        """
        for item in self.list_folder(path, recursive):
            if isinstance(item, DropboxFile):
                yield item

    def get_file_metadata(self, path: str) -> DropboxFile:
        """
        Get metadata for a specific file.

        Args:
            path: Dropbox file path.

        Returns:
            DropboxFile with metadata.

        Raises:
            DropboxError: If file not found or other error.
        """
        try:
            metadata = self._retry_handler.execute(
                self.client.files_get_metadata,
                path,
                include_media_info=True,
            )

            if not isinstance(metadata, FileMetadata):
                raise DropboxError(f"Path is not a file: {path}", error_code="not_a_file")

            return DropboxFile.from_metadata(metadata)

        except ApiError as e:
            self._handle_api_error(e, "get_metadata")
            raise  # Will not reach here, but needed for type checker

    def download_file(self, path: str) -> tuple[bytes, DropboxFile]:
        """
        Download a file's content.

        Args:
            path: Dropbox file path.

        Returns:
            Tuple of (file content bytes, file metadata).

        Note:
            For large files, use stream_download instead.
        """
        try:
            metadata, response = self._retry_handler.execute(
                self.client.files_download,
                path,
            )

            content = response.content
            file_info = DropboxFile.from_metadata(metadata)

            logger.debug(f"Downloaded {path} ({len(content)} bytes)")
            return content, file_info

        except ApiError as e:
            self._handle_api_error(e, "download")
            raise

    def stream_download(
        self,
        path: str,
        chunk_size: int = 1024 * 1024,  # 1MB chunks
    ) -> Generator[tuple[bytes, DropboxFile], None, None]:
        """
        Stream download a file in chunks.

        This is memory-efficient for large files.

        Args:
            path: Dropbox file path.
            chunk_size: Size of chunks to yield.

        Yields:
            Tuples of (chunk bytes, file metadata).
            The first yield includes full metadata, subsequent yields
            have the same metadata reference.
        """
        try:
            metadata, response = self._retry_handler.execute(
                self.client.files_download,
                path,
            )

            file_info = DropboxFile.from_metadata(metadata)

            # Stream the response content
            for chunk in response.iter_content(chunk_size=chunk_size):
                if chunk:
                    yield chunk, file_info

        except ApiError as e:
            self._handle_api_error(e, "stream_download")
            raise

    def download_to_stream(
        self,
        path: str,
        output_stream: BinaryIO,
        chunk_size: int = 1024 * 1024,
    ) -> tuple[int, str, DropboxFile]:
        """
        Download a file directly to a stream/file object.

        Args:
            path: Dropbox file path.
            output_stream: File-like object to write to.
            chunk_size: Size of chunks for streaming.

        Returns:
            Tuple of (bytes written, content hash, file metadata).
        """
        hasher = DropboxStreamingHasher()
        total_bytes = 0

        try:
            metadata, response = self._retry_handler.execute(
                self.client.files_download,
                path,
            )

            file_info = DropboxFile.from_metadata(metadata)

            for chunk in response.iter_content(chunk_size=chunk_size):
                if chunk:
                    hasher.update(chunk)
                    output_stream.write(chunk)
                    total_bytes += len(chunk)

            computed_hash = hasher.hexdigest()

            # Verify hash matches
            if file_info.content_hash and computed_hash != file_info.content_hash:
                logger.warning(
                    f"Hash mismatch for {path}: "
                    f"expected {file_info.content_hash}, got {computed_hash}"
                )

            return total_bytes, computed_hash, file_info

        except ApiError as e:
            self._handle_api_error(e, "download_to_stream")
            raise

    def get_space_usage(self) -> dict[str, int]:
        """
        Get Dropbox space usage information.

        Returns:
            Dictionary with 'used' and 'allocated' bytes.
        """
        try:
            usage = self.client.users_get_space_usage()

            result = {
                "used": usage.used,
                "allocated": 0,
            }

            # Handle different allocation types
            if usage.allocation.is_individual():
                result["allocated"] = usage.allocation.get_individual().allocated
            elif usage.allocation.is_team():
                team = usage.allocation.get_team()
                result["allocated"] = team.allocated if hasattr(team, "allocated") else 0

            return result

        except ApiError as e:
            logger.error(f"Failed to get space usage: {e}")
            return {"used": 0, "allocated": 0}

    def get_account_info(self) -> dict[str, str]:
        """
        Get current account information.

        Returns:
            Dictionary with account details.
        """
        try:
            account = self.client.users_get_current_account()
            return {
                "account_id": account.account_id,
                "email": account.email,
                "name": account.name.display_name,
                "account_type": account.account_type._tag,
            }
        except ApiError as e:
            logger.error(f"Failed to get account info: {e}")
            return {}

    def path_exists(self, path: str) -> bool:
        """Check if a path exists in Dropbox."""
        try:
            self.client.files_get_metadata(path)
            return True
        except ApiError as e:
            if hasattr(e.error, "is_path") and e.error.is_path():
                return False
            raise

    def get_folder_path_components(self, file_path: str) -> list[str]:
        """
        Get list of folder path components from a file path.

        Args:
            file_path: Full file path like "/folder1/folder2/file.jpg"

        Returns:
            List of folder paths: ["/folder1", "/folder1/folder2"]
        """
        path = PurePosixPath(file_path)
        components = []

        # Build up the path components
        current = PurePosixPath("/")
        for part in path.parts[1:-1]:  # Skip root and filename
            current = current / part
            components.append(str(current))

        return components
