"""
Main migration orchestrator.

Coordinates the migration of files from Dropbox to Google Drive,
handling concurrent uploads, progress tracking, and error recovery.
"""

from __future__ import annotations

import io
import logging
import signal
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed, Future
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePosixPath
from typing import Callable

from tqdm import tqdm

from ..config import MigrationConfig
from ..database import CheckpointDatabase, FileRecord, FolderRecord, UploadStatus, MigrationStats
from ..services.dropbox_service import DropboxService, DropboxFile
from ..services.google_drive_service import GoogleDriveService
from ..utils.exceptions import (
    DropboxDriveBackupError,
    RateLimitError,
    QuotaExceededError,
    UploadError,
    FileTooLargeError,
)
from ..utils.logging_config import format_size
from .file_filter import FileFilter

logger = logging.getLogger(__name__)


@dataclass
class MigrationResult:
    """Result of a single file migration."""
    success: bool
    file_record: FileRecord
    error: str = ""
    google_drive_id: str = ""


class Migrator:
    """
    Orchestrates the migration from Dropbox to Google Drive.

    Features:
    - Concurrent file processing with configurable workers
    - Progress tracking with tqdm
    - Checkpoint-based resume capability
    - Graceful shutdown handling
    - Dry-run mode for testing
    """

    def __init__(
        self,
        dropbox_service: DropboxService,
        google_drive_service: GoogleDriveService,
        checkpoint_db: CheckpointDatabase,
        file_filter: FileFilter,
        config: MigrationConfig,
    ) -> None:
        """
        Initialize the migrator.

        Args:
            dropbox_service: Authenticated Dropbox service.
            google_drive_service: Authenticated Google Drive service.
            checkpoint_db: Checkpoint database for state persistence.
            file_filter: File filter for determining which files to migrate.
            config: Migration configuration.
        """
        self.dropbox = dropbox_service
        self.google_drive = google_drive_service
        self.checkpoint_db = checkpoint_db
        self.file_filter = file_filter
        self.config = config

        # Shutdown handling
        self._shutdown_requested = threading.Event()
        self._original_sigint_handler = None
        self._original_sigterm_handler = None

        # Progress tracking
        self._progress_bar: tqdm | None = None
        self._stats = MigrationStats()

        # Worker pool
        self._executor: ThreadPoolExecutor | None = None

    def run(self) -> MigrationStats:
        """
        Run the migration process.

        Returns:
            MigrationStats with final statistics.
        """
        logger.info("=" * 60)
        logger.info("Starting Dropbox to Google Drive Migration")
        logger.info("=" * 60)

        self._stats.start_time = datetime.utcnow()
        self._setup_signal_handlers()

        try:
            # Phase 1: Initialize Google Drive root folder
            self._initialize_google_drive()

            # Phase 2: Discover files (or resume from checkpoint)
            self._discover_files()

            # Phase 3: Process files
            self._process_files()

            # Phase 4: Finalize
            self._finalize()

        except KeyboardInterrupt:
            logger.info("\nMigration interrupted by user")
        except QuotaExceededError as e:
            logger.error(f"Storage quota exceeded: {e}")
        except DropboxDriveBackupError as e:
            logger.error(f"Migration error: {e}")
        finally:
            self._cleanup()
            self._stats.end_time = datetime.utcnow()

        return self._stats

    def _setup_signal_handlers(self) -> None:
        """Set up signal handlers for graceful shutdown."""
        def signal_handler(signum, frame):
            if self._shutdown_requested.is_set():
                logger.warning("Force shutdown requested, exiting immediately...")
                sys.exit(1)
            else:
                logger.info("\nShutdown requested, finishing current uploads...")
                self._shutdown_requested.set()

        if sys.platform != "win32":
            self._original_sigint_handler = signal.signal(signal.SIGINT, signal_handler)
            self._original_sigterm_handler = signal.signal(signal.SIGTERM, signal_handler)
        else:
            self._original_sigint_handler = signal.signal(signal.SIGINT, signal_handler)

    def _restore_signal_handlers(self) -> None:
        """Restore original signal handlers."""
        if self._original_sigint_handler:
            signal.signal(signal.SIGINT, self._original_sigint_handler)
        if self._original_sigterm_handler and sys.platform != "win32":
            signal.signal(signal.SIGTERM, self._original_sigterm_handler)

    def _initialize_google_drive(self) -> None:
        """Initialize Google Drive root folder and load folder cache."""
        logger.info("Initializing Google Drive...")

        # Create or find root backup folder
        root_folder_id = self.google_drive.initialize_root_folder(
            self.config.google_drive_root_folder_name
        )

        # Load folder cache from checkpoint
        folder_cache = self.checkpoint_db.get_all_folders()
        if folder_cache:
            self.google_drive.load_folder_cache(folder_cache)
            logger.info(f"Loaded {len(folder_cache)} cached folders")

        # Show quota info
        quota = self.google_drive.get_storage_quota()
        if quota:
            logger.info(
                f"Google Drive quota: {format_size(quota.get('usage', 0))} used "
                f"of {format_size(quota.get('limit', 0))} "
                f"({format_size(quota.get('remaining', 0))} remaining)"
            )

    def _discover_files(self) -> None:
        """Discover files to migrate or resume from checkpoint."""
        # Check for existing checkpoint
        existing_stats = self.checkpoint_db.get_stats()

        if existing_stats.total_files > 0 and self.config.resume:
            logger.info(
                f"Resuming migration: {existing_stats.total_files} files in checkpoint "
                f"({existing_stats.completed_files} completed, "
                f"{existing_stats.pending_files} pending)"
            )

            # Reset any in-progress files
            reset_count = self.checkpoint_db.reset_in_progress()
            if reset_count > 0:
                logger.info(f"Reset {reset_count} in-progress files to pending")

            self._stats = existing_stats
            return

        # Fresh discovery
        logger.info(f"Discovering files in Dropbox: {self.config.dropbox_root}")

        discovered = 0
        included = 0

        # Use tqdm for discovery progress
        with tqdm(desc="Discovering files", unit=" files", dynamic_ncols=True) as pbar:
            for file in self.dropbox.list_files_only(
                path=self.config.dropbox_root if self.config.dropbox_root != "/" else "",
                recursive=True,
            ):
                if self._shutdown_requested.is_set():
                    break

                discovered += 1
                pbar.update(1)

                # Apply filter
                filter_result = self.file_filter.should_include(file)
                if not filter_result:
                    logger.debug(f"Skipping {file.path}: {filter_result.reason}")
                    continue

                # Check for existing record
                if self.checkpoint_db.file_exists(file.path):
                    continue

                # Create file record
                record = FileRecord(
                    dropbox_path=file.path,
                    dropbox_id=file.id,
                    dropbox_rev=file.rev,
                    dropbox_content_hash=file.content_hash,
                    dropbox_modified=file.server_modified,
                    file_name=file.name,
                    file_size=file.size,
                    mime_type=file.mime_type,
                    status=UploadStatus.PENDING,
                )

                self.checkpoint_db.add_file(record)
                included += 1

                pbar.set_postfix({"included": included})

        logger.info(f"Discovery complete: {included} files to migrate out of {discovered} found")
        self.file_filter.log_stats()

        # Update stats
        self._stats = self.checkpoint_db.get_stats()

    def _process_files(self) -> None:
        """Process all pending files with concurrent workers."""
        stats = self.checkpoint_db.get_stats()
        total_pending = stats.pending_files + stats.in_progress_files

        if total_pending == 0:
            logger.info("No files to process")
            return

        logger.info(f"Processing {total_pending} files with {self.config.max_workers} workers")

        if self.config.dry_run:
            logger.info("DRY RUN MODE - No files will be uploaded")
            self._dry_run_process()
            return

        # Create thread pool
        self._executor = ThreadPoolExecutor(max_workers=self.config.max_workers)

        try:
            # Create progress bar
            with tqdm(
                total=stats.total_files,
                initial=stats.completed_files + stats.skipped_files,
                desc="Migrating",
                unit=" files",
                dynamic_ncols=True,
            ) as pbar:
                self._progress_bar = pbar

                # Process files in batches
                while not self._shutdown_requested.is_set():
                    pending_files = self.checkpoint_db.get_pending_files(
                        limit=self.config.max_workers * 2
                    )

                    if not pending_files:
                        break

                    # Submit tasks
                    futures: dict[Future, FileRecord] = {}
                    for record in pending_files:
                        if self._shutdown_requested.is_set():
                            break

                        future = self._executor.submit(self._process_single_file, record)
                        futures[future] = record

                    # Wait for completion
                    for future in as_completed(futures):
                        if self._shutdown_requested.is_set():
                            break

                        record = futures[future]
                        try:
                            result = future.result()
                            self._handle_result(result, pbar)
                        except Exception as e:
                            logger.error(f"Unexpected error processing {record.dropbox_path}: {e}")
                            record.mark_failed(str(e))
                            self.checkpoint_db.update_file(record)
                            pbar.update(1)

        finally:
            self._executor.shutdown(wait=True)
            self._executor = None
            self._progress_bar = None

    def _dry_run_process(self) -> None:
        """Process files in dry-run mode (no actual uploads)."""
        with tqdm(
            total=self._stats.total_files,
            desc="Dry run",
            unit=" files",
            dynamic_ncols=True,
        ) as pbar:
            for record in self.checkpoint_db.iterate_all_files():
                if self._shutdown_requested.is_set():
                    break

                if record.status != UploadStatus.PENDING:
                    pbar.update(1)
                    continue

                # Determine target path
                folder_path = str(PurePosixPath(record.dropbox_path).parent)
                target_folder = f"[Google Drive]/{self.config.google_drive_root_folder_name}{folder_path}"

                logger.info(
                    f"[DRY RUN] Would upload: {record.dropbox_path} "
                    f"({format_size(record.file_size)}) -> {target_folder}"
                )

                pbar.update(1)

    def _process_single_file(self, record: FileRecord) -> MigrationResult:
        """
        Process a single file migration.

        Args:
            record: File record to process.

        Returns:
            MigrationResult with outcome.
        """
        try:
            # Mark as in progress
            record.mark_in_progress()
            self.checkpoint_db.update_file(record)

            # Check for existing upload (duplicate by hash)
            if record.dropbox_content_hash:
                existing = self.checkpoint_db.get_file_by_hash(record.dropbox_content_hash)
                if existing and existing.google_drive_id:
                    logger.debug(f"Duplicate detected (by hash): {record.dropbox_path}")
                    record.mark_completed(existing.google_drive_id)
                    record.google_drive_id = existing.google_drive_id
                    self.checkpoint_db.update_file(record)
                    return MigrationResult(
                        success=True,
                        file_record=record,
                        google_drive_id=existing.google_drive_id,
                    )

            # Ensure folder structure exists
            folder_path = str(PurePosixPath(record.dropbox_path).parent)
            parent_folder_id = self.google_drive.ensure_folder_path(folder_path)

            # Save folder to cache
            self._cache_folder_path(folder_path, parent_folder_id)

            # Check if file already exists in Google Drive
            existing_file = self.google_drive.file_exists(record.file_name, parent_folder_id)
            if existing_file:
                logger.debug(f"File already exists in Drive: {record.dropbox_path}")
                record.mark_completed(existing_file.id)
                self.checkpoint_db.update_file(record)
                return MigrationResult(
                    success=True,
                    file_record=record,
                    google_drive_id=existing_file.id,
                )

            # Download from Dropbox and upload to Google Drive
            drive_file = self._transfer_file(record, parent_folder_id)

            # Mark as completed
            record.mark_completed(drive_file.id)
            self.checkpoint_db.update_file(record)

            return MigrationResult(
                success=True,
                file_record=record,
                google_drive_id=drive_file.id,
            )

        except RateLimitError as e:
            logger.warning(f"Rate limited, will retry later: {e}")
            record.status = UploadStatus.PENDING  # Reset to pending for retry
            self.checkpoint_db.update_file(record)
            raise

        except QuotaExceededError as e:
            logger.error(f"Quota exceeded: {e}")
            record.mark_failed("Quota exceeded")
            self.checkpoint_db.update_file(record)
            raise

        except Exception as e:
            error_msg = str(e)
            logger.error(f"Failed to migrate {record.dropbox_path}: {error_msg}")
            record.mark_failed(error_msg)
            self.checkpoint_db.update_file(record)
            return MigrationResult(
                success=False,
                file_record=record,
                error=error_msg,
            )

    def _transfer_file(self, record: FileRecord, parent_folder_id: str):
        """
        Download file from Dropbox and upload to Google Drive.

        Uses streaming to minimize memory usage.
        """
        logger.debug(f"Transferring: {record.dropbox_path} ({format_size(record.file_size)})")

        # Stream download from Dropbox into buffer
        buffer = io.BytesIO()
        bytes_written = 0

        for chunk, file_info in self.dropbox.stream_download(
            record.dropbox_path,
            chunk_size=self.config.chunk_size,
        ):
            buffer.write(chunk)
            bytes_written += len(chunk)

        buffer.seek(0)

        # Upload to Google Drive
        drive_file = self.google_drive.upload_file(
            content=buffer,
            filename=record.file_name,
            parent_id=parent_folder_id,
            mime_type=record.mime_type,
            resumable=record.file_size > self.config.resumable_upload_threshold,
        )

        logger.debug(f"Uploaded: {record.dropbox_path} -> {drive_file.id}")
        return drive_file

    def _cache_folder_path(self, folder_path: str, folder_id: str) -> None:
        """Cache folder path to database."""
        if not self.checkpoint_db.get_folder(folder_path):
            folder_record = FolderRecord(
                dropbox_path=folder_path,
                google_drive_id=folder_id,
            )
            self.checkpoint_db.add_folder(folder_record)

    def _handle_result(self, result: MigrationResult, pbar: tqdm) -> None:
        """Handle migration result and update progress."""
        if result.success:
            self._stats.completed_files += 1
            self._stats.transferred_bytes += result.file_record.file_size
        else:
            self._stats.failed_files += 1

        pbar.update(1)
        pbar.set_postfix({
            "ok": self._stats.completed_files,
            "fail": self._stats.failed_files,
        })

    def _finalize(self) -> None:
        """Finalize migration and log summary."""
        self._stats = self.checkpoint_db.get_stats()

        logger.info("=" * 60)
        logger.info("Migration Summary")
        logger.info("=" * 60)
        logger.info(f"Total files:      {self._stats.total_files}")
        logger.info(f"Completed:        {self._stats.completed_files}")
        logger.info(f"Skipped:          {self._stats.skipped_files}")
        logger.info(f"Failed:           {self._stats.failed_files}")
        logger.info(f"Pending:          {self._stats.pending_files}")
        logger.info(f"Data transferred: {format_size(self._stats.transferred_bytes)}")
        logger.info(f"Success rate:     {self._stats.success_rate:.1f}%")
        logger.info("=" * 60)

        if self._stats.failed_files > 0:
            logger.warning(
                f"Some files failed. Run with --resume to retry failed files."
            )

    def _cleanup(self) -> None:
        """Clean up resources."""
        self._restore_signal_handlers()

        if self._executor:
            self._executor.shutdown(wait=False)
            self._executor = None

        # Optimize database
        try:
            self.checkpoint_db.vacuum()
        except Exception:
            pass


def create_migrator(
    dropbox_service: DropboxService,
    google_drive_service: GoogleDriveService,
    checkpoint_db: CheckpointDatabase,
    config: MigrationConfig,
) -> Migrator:
    """
    Factory function to create a configured Migrator.

    Args:
        dropbox_service: Authenticated Dropbox service.
        google_drive_service: Authenticated Google Drive service.
        checkpoint_db: Checkpoint database.
        config: Migration configuration.

    Returns:
        Configured Migrator instance.
    """
    file_filter = FileFilter(config)

    return Migrator(
        dropbox_service=dropbox_service,
        google_drive_service=google_drive_service,
        checkpoint_db=checkpoint_db,
        file_filter=file_filter,
        config=config,
    )
