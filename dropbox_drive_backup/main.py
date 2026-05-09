#!/usr/bin/env python3
"""
Dropbox to Google Drive Backup Tool

A production-quality Python application for migrating and backing up
photos and videos from Dropbox to Google Drive.

Usage:
    python main.py --dropbox-root "/Camera Uploads"
    python main.py --resume
    python main.py --dry-run
    python main.py --workers 4
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import load_config, MigrationConfig
from .auth import DropboxAuthenticator, GoogleDriveAuthenticator
from .database import CheckpointDatabase
from .services import DropboxService, GoogleDriveService
from .migration import Migrator, FileFilter
from .utils.logging_config import setup_logging, format_size
from .utils.exceptions import DropboxDriveBackupError, AuthenticationError


def parse_args() -> argparse.Namespace:
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(
        description="Migrate photos and videos from Dropbox to Google Drive",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
    # Migrate entire Dropbox
    python -m dropbox_drive_backup

    # Migrate specific folder
    python -m dropbox_drive_backup --dropbox-root "/Camera Uploads"

    # Resume interrupted migration
    python -m dropbox_drive_backup --resume

    # Dry run (no actual uploads)
    python -m dropbox_drive_backup --dry-run

    # Use more workers for faster migration
    python -m dropbox_drive_backup --workers 8

Environment Variables:
    DROPBOX_APP_KEY         Dropbox API app key
    DROPBOX_APP_SECRET      Dropbox API app secret
    GOOGLE_CREDENTIALS_FILE Path to Google OAuth credentials file

For full documentation, see README.md
        """,
    )

    # Source/destination options
    parser.add_argument(
        "--dropbox-root",
        type=str,
        default="/",
        help="Dropbox folder to migrate from (default: /)",
    )
    parser.add_argument(
        "--gdrive-folder",
        type=str,
        default="Dropbox Backup",
        help="Google Drive folder name for backup (default: 'Dropbox Backup')",
    )

    # Operation modes
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Resume from last checkpoint (default behavior)",
    )
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="Start fresh, ignoring existing checkpoint",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be done without making changes",
    )

    # Performance options
    parser.add_argument(
        "--workers",
        type=int,
        default=4,
        help="Number of concurrent upload workers (default: 4)",
    )
    parser.add_argument(
        "--chunk-size",
        type=int,
        default=5,
        help="Upload chunk size in MB (default: 5)",
    )

    # Filter options
    parser.add_argument(
        "--max-size",
        type=float,
        default=0,
        help="Maximum file size in GB to migrate (default: no limit)",
    )

    # Database options
    parser.add_argument(
        "--db",
        type=Path,
        default=Path("checkpoint.db"),
        help="Path to checkpoint database (default: checkpoint.db)",
    )

    # Logging options
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Enable verbose logging",
    )
    parser.add_argument(
        "--log-file",
        type=Path,
        help="Write logs to file",
    )

    # Utility commands
    parser.add_argument(
        "--status",
        action="store_true",
        help="Show migration status and exit",
    )
    parser.add_argument(
        "--reset-failed",
        action="store_true",
        help="Reset failed files for retry",
    )
    parser.add_argument(
        "--quota",
        action="store_true",
        help="Show storage quota information and exit",
    )

    # Configuration
    parser.add_argument(
        "--env-file",
        type=Path,
        help="Path to .env file",
    )

    return parser.parse_args()


def show_status(checkpoint_db: CheckpointDatabase) -> None:
    """Display migration status."""
    stats = checkpoint_db.get_stats()

    print("\n" + "=" * 50)
    print("Migration Status")
    print("=" * 50)
    print(f"Total files:      {stats.total_files:,}")
    print(f"Completed:        {stats.completed_files:,}")
    print(f"Skipped:          {stats.skipped_files:,}")
    print(f"Failed:           {stats.failed_files:,}")
    print(f"Pending:          {stats.pending_files:,}")
    print(f"In Progress:      {stats.in_progress_files:,}")
    print(f"Total size:       {format_size(stats.total_bytes)}")
    print(f"Transferred:      {format_size(stats.transferred_bytes)}")
    print(f"Progress:         {stats.progress_percentage:.1f}%")
    print("=" * 50)


def show_quota(
    dropbox_service: DropboxService,
    google_drive_service: GoogleDriveService,
) -> None:
    """Display storage quota information."""
    print("\n" + "=" * 50)
    print("Storage Quota Information")
    print("=" * 50)

    # Dropbox quota
    print("\nDropbox:")
    dropbox_usage = dropbox_service.get_space_usage()
    if dropbox_usage:
        print(f"  Used:      {format_size(dropbox_usage.get('used', 0))}")
        print(f"  Allocated: {format_size(dropbox_usage.get('allocated', 0))}")

    # Google Drive quota
    print("\nGoogle Drive:")
    gdrive_quota = google_drive_service.get_storage_quota()
    if gdrive_quota:
        print(f"  Used:      {format_size(gdrive_quota.get('usage', 0))}")
        print(f"  Limit:     {format_size(gdrive_quota.get('limit', 0))}")
        print(f"  Remaining: {format_size(gdrive_quota.get('remaining', 0))}")

    print("=" * 50)


def main() -> int:
    """Main entry point."""
    args = parse_args()

    # Set up logging
    log_level = "DEBUG" if args.verbose else "INFO"
    logger = setup_logging(
        level=log_level,
        log_file=args.log_file,
        use_colors=True,
        use_tqdm_handler=True,
    )

    try:
        # Load configuration
        config = load_config(args.env_file)

        # Override config with command line arguments
        config.migration.dropbox_root = args.dropbox_root
        config.migration.google_drive_root_folder_name = args.gdrive_folder
        config.migration.max_workers = min(args.workers, 10)  # Cap at 10
        config.migration.chunk_size = args.chunk_size * 1024 * 1024
        config.migration.dry_run = args.dry_run
        config.migration.resume = not args.fresh
        config.migration.database_path = args.db
        config.migration.verbose = args.verbose

        if args.max_size > 0:
            config.migration.max_file_size = int(args.max_size * 1024 * 1024 * 1024)

        # Validate configuration
        errors = config.validate()
        if errors and not args.status:
            for error in errors:
                logger.error(f"Configuration error: {error}")
            return 1

        # Initialize checkpoint database
        checkpoint_db = CheckpointDatabase(config.migration.database_path)

        # Handle utility commands that only need the database
        if args.status:
            show_status(checkpoint_db)
            return 0

        if args.reset_failed:
            reset_count = checkpoint_db.reset_failed()
            logger.info(f"Reset {reset_count} failed files to pending")
            return 0

        # Authenticate with Dropbox
        logger.info("Authenticating with Dropbox...")
        dropbox_auth = DropboxAuthenticator(config.dropbox)
        dropbox_client = dropbox_auth.authenticate()
        dropbox_service = DropboxService(dropbox_client, config.migration)

        # Authenticate with Google Drive
        logger.info("Authenticating with Google Drive...")
        google_auth = GoogleDriveAuthenticator(config.google_drive)
        google_service = google_auth.authenticate()
        google_drive_service = GoogleDriveService(
            google_service,
            google_auth.get_credentials(),
            config.migration,
        )

        # Handle quota command
        if args.quota:
            show_quota(dropbox_service, google_drive_service)
            return 0

        # Create file filter
        file_filter = FileFilter(config.migration)

        # Create and run migrator
        migrator = Migrator(
            dropbox_service=dropbox_service,
            google_drive_service=google_drive_service,
            checkpoint_db=checkpoint_db,
            file_filter=file_filter,
            config=config.migration,
        )

        stats = migrator.run()

        # Return appropriate exit code
        if stats.failed_files > 0:
            return 2  # Partial failure
        return 0

    except AuthenticationError as e:
        logger.error(f"Authentication failed: {e}")
        return 1

    except DropboxDriveBackupError as e:
        logger.error(f"Migration error: {e}")
        return 1

    except KeyboardInterrupt:
        logger.info("\nMigration cancelled by user")
        return 130

    except Exception as e:
        logger.exception(f"Unexpected error: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
