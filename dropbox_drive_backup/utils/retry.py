"""
Retry utilities with exponential backoff for API calls.

Provides decorators and context managers for handling transient failures
with configurable retry strategies.
"""

from __future__ import annotations

import logging
import random
import time
from functools import wraps
from typing import Any, Callable, Type, TypeVar

from .exceptions import (
    RateLimitError,
    RetryableError,
    DropboxDriveBackupError,
)

logger = logging.getLogger(__name__)

T = TypeVar("T")
F = TypeVar("F", bound=Callable[..., Any])


class RetryHandler:
    """
    Handler for retry logic with exponential backoff.

    Supports configurable retry counts, delays, and jitter.
    """

    def __init__(
        self,
        max_retries: int = 5,
        base_delay: float = 1.0,
        max_delay: float = 60.0,
        exponential_base: float = 2.0,
        jitter: bool = True,
        retryable_exceptions: tuple[Type[Exception], ...] | None = None,
    ) -> None:
        """
        Initialize retry handler.

        Args:
            max_retries: Maximum number of retry attempts.
            base_delay: Initial delay between retries in seconds.
            max_delay: Maximum delay between retries in seconds.
            exponential_base: Base for exponential backoff calculation.
            jitter: Whether to add random jitter to delays.
            retryable_exceptions: Tuple of exception types to retry on.
        """
        self.max_retries = max_retries
        self.base_delay = base_delay
        self.max_delay = max_delay
        self.exponential_base = exponential_base
        self.jitter = jitter
        self.retryable_exceptions = retryable_exceptions or (
            RetryableError,
            ConnectionError,
            TimeoutError,
        )

    def calculate_delay(self, attempt: int, retry_after: float | None = None) -> float:
        """
        Calculate delay for the given attempt number.

        Args:
            attempt: Current attempt number (0-indexed).
            retry_after: Optional explicit retry-after value from API.

        Returns:
            Delay in seconds before next retry.
        """
        if retry_after is not None:
            return min(retry_after, self.max_delay)

        # Exponential backoff
        delay = self.base_delay * (self.exponential_base ** attempt)

        # Apply jitter (±25% of delay)
        if self.jitter:
            jitter_range = delay * 0.25
            delay = delay + random.uniform(-jitter_range, jitter_range)

        return min(delay, self.max_delay)

    def should_retry(self, exception: Exception, attempt: int) -> bool:
        """
        Determine if operation should be retried.

        Args:
            exception: The exception that occurred.
            attempt: Current attempt number.

        Returns:
            True if retry should be attempted.
        """
        if attempt >= self.max_retries:
            return False

        return isinstance(exception, self.retryable_exceptions)

    def execute(
        self,
        func: Callable[..., T],
        *args: Any,
        **kwargs: Any,
    ) -> T:
        """
        Execute function with retry logic.

        Args:
            func: Function to execute.
            *args: Positional arguments for function.
            **kwargs: Keyword arguments for function.

        Returns:
            Result of function execution.

        Raises:
            Exception: The last exception if all retries are exhausted.
        """
        last_exception: Exception | None = None

        for attempt in range(self.max_retries + 1):
            try:
                return func(*args, **kwargs)
            except Exception as e:
                last_exception = e

                if not self.should_retry(e, attempt):
                    logger.error(
                        f"Non-retryable error or max retries exceeded: {e}",
                        exc_info=True,
                    )
                    raise

                # Get retry_after if available
                retry_after = getattr(e, "retry_after", None)
                delay = self.calculate_delay(attempt, retry_after)

                logger.warning(
                    f"Attempt {attempt + 1}/{self.max_retries + 1} failed: {e}. "
                    f"Retrying in {delay:.2f}s..."
                )

                time.sleep(delay)

        # This should not be reached, but just in case
        if last_exception:
            raise last_exception
        raise RuntimeError("Retry loop completed without result or exception")


def retry_with_backoff(
    max_retries: int = 5,
    base_delay: float = 1.0,
    max_delay: float = 60.0,
    exponential_base: float = 2.0,
    jitter: bool = True,
    retryable_exceptions: tuple[Type[Exception], ...] | None = None,
    on_retry: Callable[[Exception, int], None] | None = None,
) -> Callable[[F], F]:
    """
    Decorator for adding retry logic to functions.

    Args:
        max_retries: Maximum number of retry attempts.
        base_delay: Initial delay between retries in seconds.
        max_delay: Maximum delay between retries in seconds.
        exponential_base: Base for exponential backoff calculation.
        jitter: Whether to add random jitter to delays.
        retryable_exceptions: Tuple of exception types to retry on.
        on_retry: Optional callback called before each retry.

    Returns:
        Decorated function with retry logic.
    """
    if retryable_exceptions is None:
        retryable_exceptions = (
            RetryableError,
            ConnectionError,
            TimeoutError,
        )

    def decorator(func: F) -> F:
        @wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            last_exception: Exception | None = None

            for attempt in range(max_retries + 1):
                try:
                    return func(*args, **kwargs)
                except Exception as e:
                    last_exception = e

                    # Check if we should retry
                    if attempt >= max_retries:
                        logger.error(
                            f"Max retries ({max_retries}) exceeded for {func.__name__}: {e}"
                        )
                        raise

                    if not isinstance(e, retryable_exceptions):
                        logger.error(f"Non-retryable error in {func.__name__}: {e}")
                        raise

                    # Calculate delay
                    retry_after = getattr(e, "retry_after", None)
                    if retry_after is not None:
                        delay = min(retry_after, max_delay)
                    else:
                        delay = base_delay * (exponential_base ** attempt)
                        if jitter:
                            jitter_range = delay * 0.25
                            delay = delay + random.uniform(-jitter_range, jitter_range)
                        delay = min(delay, max_delay)

                    logger.warning(
                        f"Attempt {attempt + 1}/{max_retries + 1} for {func.__name__} "
                        f"failed: {e}. Retrying in {delay:.2f}s..."
                    )

                    # Call on_retry callback if provided
                    if on_retry:
                        on_retry(e, attempt)

                    time.sleep(delay)

            # Should not reach here
            if last_exception:
                raise last_exception
            raise RuntimeError("Retry loop completed unexpectedly")

        return wrapper  # type: ignore[return-value]

    return decorator


class RateLimiter:
    """
    Simple rate limiter using token bucket algorithm.

    Limits the number of operations per time window.
    """

    def __init__(self, max_calls: int, time_window: float = 60.0) -> None:
        """
        Initialize rate limiter.

        Args:
            max_calls: Maximum number of calls allowed in time window.
            time_window: Time window in seconds.
        """
        self.max_calls = max_calls
        self.time_window = time_window
        self.calls: list[float] = []

    def acquire(self, timeout: float | None = None) -> bool:
        """
        Acquire permission to make a call.

        Args:
            timeout: Maximum time to wait for permission.

        Returns:
            True if permission was granted.
        """
        start_time = time.time()

        while True:
            now = time.time()

            # Remove old calls outside the time window
            self.calls = [t for t in self.calls if now - t < self.time_window]

            # Check if we can make a call
            if len(self.calls) < self.max_calls:
                self.calls.append(now)
                return True

            # Check timeout
            if timeout is not None and (now - start_time) >= timeout:
                return False

            # Wait before checking again
            oldest_call = min(self.calls)
            wait_time = self.time_window - (now - oldest_call) + 0.1
            time.sleep(min(wait_time, 1.0))

    def wait(self) -> None:
        """Wait until a call can be made."""
        self.acquire(timeout=None)


def is_rate_limit_error(exception: Exception) -> bool:
    """
    Check if exception is a rate limit error.

    Args:
        exception: Exception to check.

    Returns:
        True if exception indicates rate limiting.
    """
    if isinstance(exception, RateLimitError):
        return True

    # Check for common rate limit indicators in error message
    error_message = str(exception).lower()
    rate_limit_indicators = [
        "rate limit",
        "too many requests",
        "quota exceeded",
        "429",
        "throttl",
    ]

    return any(indicator in error_message for indicator in rate_limit_indicators)


def get_retry_after(exception: Exception) -> float | None:
    """
    Extract retry-after value from exception if available.

    Args:
        exception: Exception that may contain retry-after info.

    Returns:
        Retry-after value in seconds, or None if not available.
    """
    # Check for retry_after attribute
    if hasattr(exception, "retry_after"):
        return exception.retry_after

    # Check for response headers (common in HTTP libraries)
    if hasattr(exception, "response"):
        response = exception.response
        if hasattr(response, "headers"):
            retry_after = response.headers.get("Retry-After")
            if retry_after:
                try:
                    return float(retry_after)
                except ValueError:
                    pass

    return None
