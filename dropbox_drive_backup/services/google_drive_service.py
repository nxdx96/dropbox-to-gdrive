"""
Google Drive service layer for file operations.

Provides high-level operations for creating folders and uploading files
to Google Drive with resumable upload support for large files.
"""

from __future__ import annotations

import io
import logging
import mimetypes
import time
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, BinaryIO, Iterator

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import Resource
from googleapiclient.errors import HttpError
from googleapiclient.http import (
    MediaIoBaseUpload,
    MediaFileUpload,
    HttpRequest,
)
import httplib2

from ..config import MigrationConfig
from ..utils.exceptions import (
    GoogleDriveError,
    GoogleDriveApiError,
    RateLimitError,
    QuotaExceededError,
    UploadError,
    FolderCreationError,
)
from ..utils.retry import RetryHandler

logger = logging.getLogger(__name__)


# MIME type for Google Drive folders
FOLDER_MIME_TYPE = "application/vnd.google-apps.folder"

# Default chunk size for resumable uploads (256KB minimum, must be multiple of 256KB)
DEFAULT_CHUNK_SIZE = 5 * 1024 * 1024  # 5MB


@dataclass
class DriveFile:
    """Represents a file in Google Drive."""
    id: str
    name: str
    mime_type: str
    size: int
    parent_id: str | None = None
    web_view_link: str | None = None
    md5_checksum: str | None = None

    @classmethod
    def from_api_response(cls, data: dict[str, Any]) -> "DriveFile":
        """Create from Google Drive API response."""
        return cls(
            id=data["id"],
            name=data.get("name", ""),
            mime_type=data.get("mimeType", ""),
            size=int(data.get("size", 0)),
            parent_id=data.get("parents", [None])[0] if data.get("parents") else None,
            web_view_link=data.get("webViewLink"),
            md5_checksum=data.get("md5Checksum"),
        )


@dataclass
class DriveFolder:
    """Represents a folder in Google Drive."""
    id: str
    name: str
    parent_id: str | None = None

    @classmethod
    def from_api_response(cls, data: dict[str, Any]) -> "DriveFolder":
        """Create from Google Drive API response."""
        return cls(
            id=data["id"],
            name=data.get("name", ""),
            parent_id=data.get("parents", [None])[0] if data.get("parents") else None,
        )


class GoogleDriveService:
    """
    Service layer for Google Drive operations.

    Provides methods for:
    - Creating folders with path hierarchy
    - Uploading files with resumable upload support
    - Checking for existing files
    - Managing folder cache to reduce API calls
    """

    def __init__(
        self,
        service: Resource,
        credentials: Credentials,
        config: MigrationConfig,
    ) -> None:
        """
        Initialize the Google Drive service.

        Args:
            service: Authenticated Google Drive API service.
            credentials: Google OAuth2 credentials (for resumable uploads).
            config: Migration configuration.
        """
        self.service = service
        self.credentials = credentials
        self.config = config
        self._retry_handler = RetryHandler(
            max_retries=config.max_retries,
            base_delay=config.base_retry_delay,
            max_delay=config.max_retry_delay,
        )

        # Cache for folder IDs (path -> Google Drive ID)
        self._folder_cache: dict[str, str] = {}

        # Root folder ID (will be set during initialization)
        self._root_folder_id: str | None = None

    def _handle_http_error(self, error: HttpError, operation: str) -> None:
        """Convert Google API HTTP error to appropriate exception."""
        status_code = error.resp.status
        error_details = str(error)

        # Rate limiting (403 with userRateLimitExceeded or 429)
        if status_code == 429 or (status_code == 403 and "userRateLimitExceeded" in error_details):
            # Try to extract retry-after from headers
            retry_after = error.resp.get("retry-after")
            if retry_after:
                retry_after = float(retry_after)
            else:
                retry_after = 60.0  # Default to 60 seconds

            raise RateLimitError(
                f"Google Drive rate limit exceeded during {operation}",
                service="google_drive",
                retry_after=retry_after,
            )

        # Quota exceeded
        if status_code == 403 and ("quotaExceeded" in error_details or "storageQuotaExceeded" in error_details):
            raise QuotaExceededError(
                f"Google Drive storage quota exceeded during {operation}",
                service="google_drive",
            )

        # Not found
        if status_code == 404:
            raise GoogleDriveError(
                f"Resource not found during {operation}: {error_details}",
                error_code=404,
            )

        # Server errors (retryable)
        if status_code >= 500:
            raise GoogleDriveApiError(
                f"Google Drive server error during {operation}: {error_details}",
                error_code=status_code,
                retry_after=5.0,  # Wait 5 seconds before retry
            )

        # Other client errors
        raise GoogleDriveError(
            f"Google Drive API error during {operation}: {error_details}",
            error_code=status_code,
        )

    def initialize_root_folder(self, folder_name: str) -> str:
        """
        Initialize or get the root backup folder in Google Drive.

        Args:
            folder_name: Name for the root backup folder.

        Returns:
            Google Drive folder ID.
        """
        logger.info(f"Initializing root folder: {folder_name}")

        # Check if folder already exists
        existing_id = self._find_folder_by_name(folder_name, parent_id="root")
        if existing_id:
            logger.info(f"Using existing root folder: {folder_name} (ID: {existing_id})")
            self._root_folder_id = existing_id
            self._folder_cache[""] = existing_id
            self._folder_cache["/"] = existing_id
            return existing_id

        # Create new folder
        folder = self._create_folder(folder_name, parent_id="root")
        self._root_folder_id = folder.id
        self._folder_cache[""] = folder.id
        self._folder_cache["/"] = folder.id
        logger.info(f"Created root folder: {folder_name} (ID: {folder.id})")
        return folder.id

    def _find_folder_by_name(self, name: str, parent_id: str = "root") -> str | None:
        """
        Find a folder by name within a parent folder.

        Args:
            name: Folder name to find.
            parent_id: Parent folder ID.

        Returns:
            Folder ID if found, None otherwise.
        """
        try:
            query = (
                f"name = '{name}' and "
                f"'{parent_id}' in parents and "
                f"mimeType = '{FOLDER_MIME_TYPE}' and "
                f"trashed = false"
            )

            results = self._retry_handler.execute(
                self.service.files().list(
                    q=query,
                    spaces="drive",
                    fields="files(id, name)",
                    pageSize=1,
                ).execute
            )

            files = results.get("files", [])
            if files:
                return files[0]["id"]
            return None

        except HttpError as e:
            self._handle_http_error(e, "find_folder")
            return None

    def _create_folder(self, name: str, parent_id: str = "root") -> DriveFolder:
        """
        Create a folder in Google Drive.

        Args:
            name: Folder name.
            parent_id: Parent folder ID.

        Returns:
            Created DriveFolder.
        """
        try:
            file_metadata = {
                "name": name,
                "mimeType": FOLDER_MIME_TYPE,
                "parents": [parent_id],
            }

            result = self._retry_handler.execute(
                self.service.files().create(
                    body=file_metadata,
                    fields="id, name, parents",
                ).execute
            )

            return DriveFolder.from_api_response(result)

        except HttpError as e:
            self._handle_http_error(e, "create_folder")
            raise FolderCreationError(f"Failed to create folder: {name}", folder_path=name)

    def ensure_folder_path(self, path: str) -> str:
        """
        Ensure a folder path exists in Google Drive, creating folders as needed.

        Args:
            path: Folder path like "/folder1/folder2"

        Returns:
            Google Drive folder ID for the final folder.
        """
        # Normalize path
        if not path or path == "/":
            return self._root_folder_id or "root"

        # Check cache first
        if path in self._folder_cache:
            return self._folder_cache[path]

        # Parse path components
        path_obj = PurePosixPath(path)
        components = list(path_obj.parts)

        # Remove leading slash if present
        if components and components[0] == "/":
            components = components[1:]

        # Start from root folder
        current_parent_id = self._root_folder_id or "root"
        current_path = ""

        for folder_name in components:
            current_path = f"{current_path}/{folder_name}"

            # Check cache
            if current_path in self._folder_cache:
                current_parent_id = self._folder_cache[current_path]
                continue

            # Check if folder exists
            existing_id = self._find_folder_by_name(folder_name, current_parent_id)
            if existing_id:
                self._folder_cache[current_path] = existing_id
                current_parent_id = existing_id
            else:
                # Create folder
                logger.debug(f"Creating folder: {current_path}")
                folder = self._create_folder(folder_name, current_parent_id)
                self._folder_cache[current_path] = folder.id
                current_parent_id = folder.id

        return current_parent_id

    def load_folder_cache(self, cache: dict[str, str]) -> None:
        """
        Load folder cache from checkpoint database.

        Args:
            cache: Dictionary mapping paths to Google Drive IDs.
        """
        self._folder_cache.update(cache)
        logger.info(f"Loaded {len(cache)} folders into cache")

    def upload_file(
        self,
        content: bytes | BinaryIO,
        filename: str,
        parent_id: str,
        mime_type: str | None = None,
        resumable: bool = True,
    ) -> DriveFile:
        """
        Upload a file to Google Drive.

        Args:
            content: File content as bytes or file-like object.
            filename: Name for the file in Google Drive.
            parent_id: Parent folder ID.
            mime_type: MIME type (auto-detected if not provided).
            resumable: Whether to use resumable upload.

        Returns:
            Created DriveFile.
        """
        # Auto-detect MIME type
        if not mime_type:
            mime_type, _ = mimetypes.guess_type(filename)
            mime_type = mime_type or "application/octet-stream"

        # Prepare content
        if isinstance(content, bytes):
            fh = io.BytesIO(content)
            file_size = len(content)
        else:
            fh = content
            # Try to get size
            current_pos = fh.tell()
            fh.seek(0, 2)  # Seek to end
            file_size = fh.tell()
            fh.seek(current_pos)  # Restore position

        # Determine if we should use resumable upload
        use_resumable = resumable and file_size > self.config.resumable_upload_threshold

        try:
            file_metadata = {
                "name": filename,
                "parents": [parent_id],
            }

            if use_resumable:
                media = MediaIoBaseUpload(
                    fh,
                    mimetype=mime_type,
                    chunksize=self.config.chunk_size,
                    resumable=True,
                )
            else:
                media = MediaIoBaseUpload(
                    fh,
                    mimetype=mime_type,
                    resumable=False,
                )

            # Execute upload
            if use_resumable:
                result = self._resumable_upload(file_metadata, media)
            else:
                result = self._retry_handler.execute(
                    self.service.files().create(
                        body=file_metadata,
                        media_body=media,
                        fields="id, name, mimeType, size, parents, webViewLink, md5Checksum",
                    ).execute
                )

            return DriveFile.from_api_response(result)

        except HttpError as e:
            self._handle_http_error(e, "upload_file")
            raise UploadError(f"Failed to upload file: {filename}", file_path=filename)

    def _resumable_upload(
        self,
        file_metadata: dict[str, Any],
        media: MediaIoBaseUpload,
    ) -> dict[str, Any]:
        """
        Execute resumable upload with progress tracking.

        Args:
            file_metadata: File metadata for Google Drive.
            media: Media upload object.

        Returns:
            API response with file details.
        """
        request = self.service.files().create(
            body=file_metadata,
            media_body=media,
            fields="id, name, mimeType, size, parents, webViewLink, md5Checksum",
        )

        response = None
        retry_count = 0
        max_retries = self.config.max_retries

        while response is None:
            try:
                status, response = request.next_chunk()
                if status:
                    progress = int(status.progress() * 100)
                    logger.debug(f"Upload progress: {progress}%")

            except HttpError as e:
                if e.resp.status in [500, 502, 503, 504]:
                    # Server error, retry
                    retry_count += 1
                    if retry_count > max_retries:
                        raise
                    wait_time = min(2 ** retry_count, 60)
                    logger.warning(f"Server error during upload, retrying in {wait_time}s...")
                    time.sleep(wait_time)
                else:
                    raise

            except (httplib2.HttpLib2Error, IOError) as e:
                # Network error, retry
                retry_count += 1
                if retry_count > max_retries:
                    raise
                wait_time = min(2 ** retry_count, 60)
                logger.warning(f"Network error during upload, retrying in {wait_time}s...")
                time.sleep(wait_time)

        return response

    def upload_stream(
        self,
        stream_iterator: Iterator[bytes],
        filename: str,
        parent_id: str,
        file_size: int,
        mime_type: str | None = None,
        on_progress: callable = None,
    ) -> DriveFile:
        """
        Upload a file from a streaming iterator.

        This collects chunks into a buffer for upload.
        For very large files, consider using upload_file with a file object.

        Args:
            stream_iterator: Iterator yielding bytes chunks.
            filename: Name for the file in Google Drive.
            parent_id: Parent folder ID.
            file_size: Total file size in bytes.
            mime_type: MIME type.
            on_progress: Optional callback(bytes_uploaded, total_bytes).

        Returns:
            Created DriveFile.
        """
        # Collect stream into buffer
        buffer = io.BytesIO()
        bytes_collected = 0

        for chunk in stream_iterator:
            buffer.write(chunk)
            bytes_collected += len(chunk)
            if on_progress:
                on_progress(bytes_collected, file_size)

        buffer.seek(0)

        # Upload using regular method
        return self.upload_file(
            content=buffer,
            filename=filename,
            parent_id=parent_id,
            mime_type=mime_type,
            resumable=file_size > self.config.resumable_upload_threshold,
        )

    def file_exists(self, filename: str, parent_id: str) -> DriveFile | None:
        """
        Check if a file exists in a folder.

        Args:
            filename: File name to check.
            parent_id: Parent folder ID.

        Returns:
            DriveFile if exists, None otherwise.
        """
        try:
            query = (
                f"name = '{filename}' and "
                f"'{parent_id}' in parents and "
                f"trashed = false"
            )

            results = self._retry_handler.execute(
                self.service.files().list(
                    q=query,
                    spaces="drive",
                    fields="files(id, name, mimeType, size, parents, md5Checksum)",
                    pageSize=1,
                ).execute
            )

            files = results.get("files", [])
            if files:
                return DriveFile.from_api_response(files[0])
            return None

        except HttpError as e:
            self._handle_http_error(e, "file_exists")
            return None

    def delete_file(self, file_id: str) -> bool:
        """
        Delete a file from Google Drive.

        Args:
            file_id: Google Drive file ID.

        Returns:
            True if deleted successfully.
        """
        try:
            self._retry_handler.execute(
                self.service.files().delete(fileId=file_id).execute
            )
            return True
        except HttpError as e:
            logger.error(f"Failed to delete file {file_id}: {e}")
            return False

    def get_storage_quota(self) -> dict[str, int]:
        """
        Get Google Drive storage quota information.

        Returns:
            Dictionary with quota information.
        """
        try:
            about = self.service.about().get(
                fields="storageQuota"
            ).execute()

            quota = about.get("storageQuota", {})
            limit = int(quota.get("limit", 0))
            usage = int(quota.get("usage", 0))

            return {
                "limit": limit,
                "usage": usage,
                "usage_in_drive": int(quota.get("usageInDrive", 0)),
                "usage_in_drive_trash": int(quota.get("usageInDriveTrash", 0)),
                "remaining": limit - usage if limit > 0 else 0,
            }
        except HttpError as e:
            logger.error(f"Failed to get storage quota: {e}")
            return {}

    def get_folder_cache(self) -> dict[str, str]:
        """Get the current folder cache."""
        return self._folder_cache.copy()
