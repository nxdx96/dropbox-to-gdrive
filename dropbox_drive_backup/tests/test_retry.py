"""
Tests for the retry utilities module.
"""

from __future__ import annotations

import time
from unittest.mock import Mock, patch

import pytest

from dropbox_drive_backup.utils.retry import (
    RetryHandler,
    retry_with_backoff,
    RateLimiter,
    is_rate_limit_error,
    get_retry_after,
)
from dropbox_drive_backup.utils.exceptions import RetryableError, RateLimitError


class TestRetryHandler:
    """Tests for RetryHandler class."""

    def test_successful_execution(self) -> None:
        """Test successful execution without retries."""
        handler = RetryHandler(max_retries=3)

        def success_func() -> str:
            return "success"

        result = handler.execute(success_func)
        assert result == "success"

    def test_retry_on_retryable_error(self) -> None:
        """Test retry on retryable error."""
        handler = RetryHandler(max_retries=3, base_delay=0.01)
        call_count = 0

        def flaky_func() -> str:
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise RetryableError("Transient error")
            return "success"

        result = handler.execute(flaky_func)
        assert result == "success"
        assert call_count == 3

    def test_max_retries_exceeded(self) -> None:
        """Test that exception is raised after max retries."""
        handler = RetryHandler(max_retries=2, base_delay=0.01)

        def always_fail() -> None:
            raise RetryableError("Always fails")

        with pytest.raises(RetryableError, match="Always fails"):
            handler.execute(always_fail)

    def test_non_retryable_error(self) -> None:
        """Test that non-retryable errors are raised immediately."""
        handler = RetryHandler(max_retries=3, base_delay=0.01)
        call_count = 0

        def non_retryable() -> None:
            nonlocal call_count
            call_count += 1
            raise ValueError("Not retryable")

        with pytest.raises(ValueError, match="Not retryable"):
            handler.execute(non_retryable)

        assert call_count == 1  # Only called once

    def test_calculate_delay_exponential(self) -> None:
        """Test exponential backoff calculation."""
        handler = RetryHandler(
            base_delay=1.0,
            max_delay=60.0,
            exponential_base=2.0,
            jitter=False,
        )

        assert handler.calculate_delay(0) == 1.0
        assert handler.calculate_delay(1) == 2.0
        assert handler.calculate_delay(2) == 4.0
        assert handler.calculate_delay(3) == 8.0

    def test_calculate_delay_max_limit(self) -> None:
        """Test that delay is capped at max_delay."""
        handler = RetryHandler(
            base_delay=1.0,
            max_delay=10.0,
            exponential_base=2.0,
            jitter=False,
        )

        # 2^10 = 1024, but should be capped at 10
        assert handler.calculate_delay(10) == 10.0

    def test_calculate_delay_with_retry_after(self) -> None:
        """Test that retry_after value is respected."""
        handler = RetryHandler(base_delay=1.0, max_delay=60.0, jitter=False)

        # retry_after should take precedence
        assert handler.calculate_delay(0, retry_after=30.0) == 30.0

        # But still capped at max_delay
        assert handler.calculate_delay(0, retry_after=100.0) == 60.0

    def test_should_retry(self) -> None:
        """Test retry decision logic."""
        handler = RetryHandler(max_retries=3)

        # Should retry on retryable error
        assert handler.should_retry(RetryableError("test"), attempt=0) is True
        assert handler.should_retry(ConnectionError(), attempt=0) is True
        assert handler.should_retry(TimeoutError(), attempt=0) is True

        # Should not retry after max attempts
        assert handler.should_retry(RetryableError("test"), attempt=3) is False

        # Should not retry non-retryable errors
        assert handler.should_retry(ValueError("test"), attempt=0) is False


class TestRetryWithBackoffDecorator:
    """Tests for retry_with_backoff decorator."""

    def test_decorator_success(self) -> None:
        """Test decorator on successful function."""
        @retry_with_backoff(max_retries=3)
        def successful() -> str:
            return "success"

        result = successful()
        assert result == "success"

    def test_decorator_retry(self) -> None:
        """Test decorator retries on failure."""
        call_count = 0

        @retry_with_backoff(max_retries=3, base_delay=0.01)
        def flaky() -> str:
            nonlocal call_count
            call_count += 1
            if call_count < 2:
                raise RetryableError("Flaky")
            return "success"

        result = flaky()
        assert result == "success"
        assert call_count == 2

    def test_decorator_with_on_retry_callback(self) -> None:
        """Test decorator calls on_retry callback."""
        callback_calls = []

        def on_retry(exc: Exception, attempt: int) -> None:
            callback_calls.append((str(exc), attempt))

        @retry_with_backoff(max_retries=3, base_delay=0.01, on_retry=on_retry)
        def flaky() -> str:
            if len(callback_calls) < 2:
                raise RetryableError("Flaky")
            return "success"

        result = flaky()
        assert result == "success"
        assert len(callback_calls) == 2

    def test_decorator_preserves_function_metadata(self) -> None:
        """Test that decorator preserves function name and docstring."""
        @retry_with_backoff()
        def my_function() -> None:
            """My docstring."""
            pass

        assert my_function.__name__ == "my_function"
        assert my_function.__doc__ == "My docstring."


class TestRateLimiter:
    """Tests for RateLimiter class."""

    def test_allows_calls_under_limit(self) -> None:
        """Test that calls under limit are allowed immediately."""
        limiter = RateLimiter(max_calls=5, time_window=1.0)

        for _ in range(5):
            assert limiter.acquire(timeout=0) is True

    def test_blocks_calls_over_limit(self) -> None:
        """Test that calls over limit are blocked."""
        limiter = RateLimiter(max_calls=2, time_window=1.0)

        # First two should succeed
        assert limiter.acquire(timeout=0) is True
        assert limiter.acquire(timeout=0) is True

        # Third should fail immediately with timeout=0
        assert limiter.acquire(timeout=0) is False

    def test_allows_after_time_window(self) -> None:
        """Test that calls are allowed after time window passes."""
        limiter = RateLimiter(max_calls=1, time_window=0.1)

        assert limiter.acquire(timeout=0) is True
        assert limiter.acquire(timeout=0) is False

        # Wait for time window to pass
        time.sleep(0.15)

        assert limiter.acquire(timeout=0) is True


class TestUtilityFunctions:
    """Tests for utility functions."""

    def test_is_rate_limit_error_with_rate_limit_error(self) -> None:
        """Test detection of RateLimitError."""
        error = RateLimitError("Rate limited", service="test")
        assert is_rate_limit_error(error) is True

    def test_is_rate_limit_error_with_message(self) -> None:
        """Test detection of rate limit by error message."""
        assert is_rate_limit_error(Exception("Rate limit exceeded")) is True
        assert is_rate_limit_error(Exception("Too many requests")) is True
        assert is_rate_limit_error(Exception("Error 429")) is True
        assert is_rate_limit_error(Exception("Request throttled")) is True

    def test_is_rate_limit_error_false_positives(self) -> None:
        """Test that unrelated errors are not detected as rate limits."""
        assert is_rate_limit_error(Exception("File not found")) is False
        assert is_rate_limit_error(ValueError("Invalid input")) is False

    def test_get_retry_after_from_attribute(self) -> None:
        """Test extracting retry_after from exception attribute."""
        error = RateLimitError("test", service="test", retry_after=30.0)
        assert get_retry_after(error) == 30.0

    def test_get_retry_after_from_response_header(self) -> None:
        """Test extracting retry_after from response header."""
        mock_response = Mock()
        mock_response.headers = {"Retry-After": "60"}

        error = Exception("test")
        error.response = mock_response

        assert get_retry_after(error) == 60.0

    def test_get_retry_after_not_available(self) -> None:
        """Test when retry_after is not available."""
        error = Exception("test")
        assert get_retry_after(error) is None
