"""
Logging configuration for Dropbox Drive Backup.

Sets up structured logging with file and console handlers.
"""

from __future__ import annotations

import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import TextIO


class ColoredFormatter(logging.Formatter):
    """Custom formatter with ANSI color codes for console output."""

    # ANSI color codes
    COLORS = {
        "DEBUG": "\033[36m",      # Cyan
        "INFO": "\033[32m",       # Green
        "WARNING": "\033[33m",    # Yellow
        "ERROR": "\033[31m",      # Red
        "CRITICAL": "\033[35m",   # Magenta
    }
    RESET = "\033[0m"

    def __init__(self, fmt: str | None = None, datefmt: str | None = None, use_colors: bool = True) -> None:
        super().__init__(fmt, datefmt)
        self.use_colors = use_colors

    def format(self, record: logging.LogRecord) -> str:
        """Format log record with optional colors."""
        # Save original values
        original_levelname = record.levelname
        original_msg = record.msg

        if self.use_colors and record.levelname in self.COLORS:
            color = self.COLORS[record.levelname]
            record.levelname = f"{color}{record.levelname}{self.RESET}"

        result = super().format(record)

        # Restore original values
        record.levelname = original_levelname
        record.msg = original_msg

        return result


class TqdmLoggingHandler(logging.Handler):
    """
    Logging handler that works with tqdm progress bars.

    Writes to tqdm.write() to avoid interfering with progress bar display.
    """

    def __init__(self, stream: TextIO | None = None) -> None:
        super().__init__()
        self.stream = stream or sys.stderr

    def emit(self, record: logging.LogRecord) -> None:
        try:
            from tqdm import tqdm
            msg = self.format(record)
            tqdm.write(msg, file=self.stream)
        except ImportError:
            # Fallback if tqdm is not available
            msg = self.format(record)
            self.stream.write(msg + "\n")
            self.stream.flush()
        except Exception:
            self.handleError(record)


def setup_logging(
    level: str = "INFO",
    log_file: Path | None = None,
    use_colors: bool = True,
    use_tqdm_handler: bool = True,
) -> logging.Logger:
    """
    Configure logging for the application.

    Args:
        level: Logging level (DEBUG, INFO, WARNING, ERROR, CRITICAL).
        log_file: Optional path to log file.
        use_colors: Whether to use colored console output.
        use_tqdm_handler: Whether to use tqdm-compatible handler.

    Returns:
        Configured root logger.
    """
    # Get numeric level
    numeric_level = getattr(logging, level.upper(), logging.INFO)

    # Create root logger
    root_logger = logging.getLogger()
    root_logger.setLevel(numeric_level)

    # Remove existing handlers
    root_logger.handlers.clear()

    # Console format
    console_format = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
    date_format = "%H:%M:%S"

    # File format (more detailed)
    file_format = "%(asctime)s | %(levelname)-8s | %(name)s:%(lineno)d | %(message)s"
    file_date_format = "%Y-%m-%d %H:%M:%S"

    # Console handler
    if use_tqdm_handler:
        console_handler = TqdmLoggingHandler(sys.stderr)
    else:
        console_handler = logging.StreamHandler(sys.stderr)

    console_formatter = ColoredFormatter(
        fmt=console_format,
        datefmt=date_format,
        use_colors=use_colors and sys.stderr.isatty(),
    )
    console_handler.setFormatter(console_formatter)
    console_handler.setLevel(numeric_level)
    root_logger.addHandler(console_handler)

    # File handler (if specified)
    if log_file:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_file, encoding="utf-8")
        file_formatter = logging.Formatter(fmt=file_format, datefmt=file_date_format)
        file_handler.setFormatter(file_formatter)
        file_handler.setLevel(logging.DEBUG)  # Always log everything to file
        root_logger.addHandler(file_handler)

    # Reduce noise from third-party libraries
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("google").setLevel(logging.WARNING)
    logging.getLogger("googleapiclient").setLevel(logging.WARNING)
    logging.getLogger("dropbox").setLevel(logging.WARNING)

    # Create application logger
    app_logger = logging.getLogger("dropbox_drive_backup")
    app_logger.setLevel(numeric_level)

    return app_logger


def get_logger(name: str) -> logging.Logger:
    """
    Get a logger with the given name under the application namespace.

    Args:
        name: Logger name (will be prefixed with 'dropbox_drive_backup.').

    Returns:
        Logger instance.
    """
    full_name = f"dropbox_drive_backup.{name}" if not name.startswith("dropbox_drive_backup") else name
    return logging.getLogger(full_name)


def create_log_filename() -> str:
    """
    Create a timestamped log filename.

    Returns:
        Log filename string.
    """
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return f"migration_{timestamp}.log"


class ProgressLogger:
    """
    Logger that tracks and reports migration progress.

    Provides structured progress updates during long-running operations.
    """

    def __init__(self, logger: logging.Logger | None = None) -> None:
        self.logger = logger or get_logger("progress")
        self._stats = {
            "files_processed": 0,
            "files_uploaded": 0,
            "files_skipped": 0,
            "files_failed": 0,
            "bytes_transferred": 0,
        }
        self._start_time: datetime | None = None

    def start(self) -> None:
        """Start progress tracking."""
        self._start_time = datetime.now()
        self.logger.info("Migration started")

    def update(
        self,
        files_processed: int = 0,
        files_uploaded: int = 0,
        files_skipped: int = 0,
        files_failed: int = 0,
        bytes_transferred: int = 0,
    ) -> None:
        """Update progress statistics."""
        self._stats["files_processed"] += files_processed
        self._stats["files_uploaded"] += files_uploaded
        self._stats["files_skipped"] += files_skipped
        self._stats["files_failed"] += files_failed
        self._stats["bytes_transferred"] += bytes_transferred

    def log_file_uploaded(self, path: str, size: int) -> None:
        """Log successful file upload."""
        self.update(files_processed=1, files_uploaded=1, bytes_transferred=size)
        self.logger.info(f"Uploaded: {path} ({format_size(size)})")

    def log_file_skipped(self, path: str, reason: str) -> None:
        """Log skipped file."""
        self.update(files_processed=1, files_skipped=1)
        self.logger.debug(f"Skipped: {path} - {reason}")

    def log_file_failed(self, path: str, error: str) -> None:
        """Log failed file."""
        self.update(files_processed=1, files_failed=1)
        self.logger.error(f"Failed: {path} - {error}")

    def finish(self) -> None:
        """Log final statistics."""
        duration = datetime.now() - self._start_time if self._start_time else None
        duration_str = str(duration).split(".")[0] if duration else "unknown"

        self.logger.info(
            f"Migration completed in {duration_str}\n"
            f"  Files processed: {self._stats['files_processed']}\n"
            f"  Files uploaded:  {self._stats['files_uploaded']}\n"
            f"  Files skipped:   {self._stats['files_skipped']}\n"
            f"  Files failed:    {self._stats['files_failed']}\n"
            f"  Data transferred: {format_size(self._stats['bytes_transferred'])}"
        )

    @property
    def stats(self) -> dict[str, int]:
        """Get current statistics."""
        return self._stats.copy()


def format_size(size_bytes: int) -> str:
    """
    Format byte size in human-readable format.

    Args:
        size_bytes: Size in bytes.

    Returns:
        Human-readable size string.
    """
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if abs(size_bytes) < 1024.0:
            return f"{size_bytes:.2f} {unit}"
        size_bytes /= 1024.0
    return f"{size_bytes:.2f} PB"
