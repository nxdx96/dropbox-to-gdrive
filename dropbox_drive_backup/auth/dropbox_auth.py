"""
Dropbox OAuth2 authentication handler.

Handles the complete OAuth2 flow for Dropbox API access,
including token refresh and secure storage.
"""

from __future__ import annotations

import json
import logging
import webbrowser
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import dropbox
from dropbox import Dropbox, DropboxOAuth2FlowNoRedirect
from dropbox.exceptions import AuthError, BadInputError

from ..config import DropboxConfig
from ..utils.exceptions import DropboxAuthenticationError

logger = logging.getLogger(__name__)


@dataclass
class DropboxToken:
    """Stored Dropbox token data."""
    access_token: str
    refresh_token: str | None = None
    expires_at: str | None = None
    account_id: str | None = None
    user_id: str | None = None

    def is_expired(self) -> bool:
        """Check if the access token has expired."""
        if not self.expires_at:
            return False

        try:
            expires = datetime.fromisoformat(self.expires_at)
            # Consider expired if less than 5 minutes remaining
            buffer = 5 * 60  # 5 minutes
            return datetime.now(timezone.utc) >= expires.replace(tzinfo=timezone.utc) - \
                   __import__('datetime').timedelta(seconds=buffer)
        except (ValueError, TypeError):
            return True

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary for storage."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DropboxToken":
        """Create from dictionary."""
        return cls(
            access_token=data["access_token"],
            refresh_token=data.get("refresh_token"),
            expires_at=data.get("expires_at"),
            account_id=data.get("account_id"),
            user_id=data.get("user_id"),
        )


class DropboxAuthenticator:
    """
    Handles Dropbox OAuth2 authentication flow.

    Supports:
    - Interactive OAuth2 flow for new authorization
    - Token refresh for existing sessions
    - Secure token storage and retrieval
    """

    def __init__(self, config: DropboxConfig) -> None:
        """
        Initialize the Dropbox authenticator.

        Args:
            config: Dropbox configuration with app credentials.
        """
        self.config = config
        self._client: Dropbox | None = None
        self._token: DropboxToken | None = None

    def authenticate(self) -> Dropbox:
        """
        Authenticate with Dropbox and return a client.

        Attempts to:
        1. Use existing valid token from file
        2. Refresh expired token
        3. Initiate new OAuth2 flow if needed

        Returns:
            Authenticated Dropbox client.

        Raises:
            DropboxAuthenticationError: If authentication fails.
        """
        logger.info("Authenticating with Dropbox...")

        # Try to load existing token
        self._token = self._load_token()

        if self._token:
            if self._token.is_expired() and self._token.refresh_token:
                logger.info("Access token expired, refreshing...")
                try:
                    self._refresh_token()
                except Exception as e:
                    logger.warning(f"Failed to refresh token: {e}")
                    self._token = None
            else:
                # Verify token is still valid
                try:
                    self._client = self._create_client()
                    self._verify_client()
                    logger.info("Using existing Dropbox authentication")
                    return self._client
                except Exception as e:
                    logger.warning(f"Existing token invalid: {e}")
                    self._token = None

        # Need new authorization
        if not self._token:
            logger.info("Starting new OAuth2 authorization flow...")
            self._authorize()

        # Create and verify client
        self._client = self._create_client()
        self._verify_client()

        logger.info("Dropbox authentication successful")
        return self._client

    def _authorize(self) -> None:
        """
        Run the interactive OAuth2 authorization flow.

        Opens browser for user authorization and handles the code exchange.
        """
        if not self.config.app_key or not self.config.app_secret:
            raise DropboxAuthenticationError(
                "Dropbox app key and secret are required for authentication"
            )

        # Create OAuth2 flow
        auth_flow = DropboxOAuth2FlowNoRedirect(
            consumer_key=self.config.app_key,
            consumer_secret=self.config.app_secret,
            token_access_type="offline",  # Request refresh token
            scope=[
                "files.metadata.read",
                "files.content.read",
                "account_info.read",
            ],
        )

        # Get authorization URL
        authorize_url = auth_flow.start()

        print("\n" + "=" * 60)
        print("DROPBOX AUTHORIZATION REQUIRED")
        print("=" * 60)
        print(f"\n1. Go to: {authorize_url}")
        print("\n2. Click 'Allow' to authorize this app")
        print("\n3. Copy the authorization code and paste it below")
        print("=" * 60)

        # Try to open browser automatically
        try:
            webbrowser.open(authorize_url)
            print("\n(Browser opened automatically)")
        except Exception:
            pass

        # Get authorization code from user
        auth_code = input("\nEnter the authorization code: ").strip()

        if not auth_code:
            raise DropboxAuthenticationError("No authorization code provided")

        # Exchange code for tokens
        try:
            oauth_result = auth_flow.finish(auth_code)
        except BadInputError as e:
            raise DropboxAuthenticationError(
                f"Invalid authorization code: {e}"
            )
        except Exception as e:
            raise DropboxAuthenticationError(
                f"Failed to complete OAuth2 flow: {e}"
            )

        # Store token
        expires_at = None
        if oauth_result.expires_at:
            expires_at = oauth_result.expires_at.isoformat()

        self._token = DropboxToken(
            access_token=oauth_result.access_token,
            refresh_token=oauth_result.refresh_token,
            expires_at=expires_at,
            account_id=oauth_result.account_id,
            user_id=oauth_result.user_id,
        )

        self._save_token()
        print("\nAuthorization successful! Token saved.")

    def _refresh_token(self) -> None:
        """Refresh the access token using refresh token."""
        if not self._token or not self._token.refresh_token:
            raise DropboxAuthenticationError("No refresh token available")

        try:
            # Create a temporary client for token refresh
            dbx = Dropbox(
                oauth2_access_token=self._token.access_token,
                oauth2_refresh_token=self._token.refresh_token,
                app_key=self.config.app_key,
                app_secret=self.config.app_secret,
            )

            # This will automatically refresh the token
            dbx.check_and_refresh_access_token()

            # Update stored token (the client may have new access token)
            # Note: The refresh_token stays the same
            self._token = DropboxToken(
                access_token=dbx._oauth2_access_token,
                refresh_token=self._token.refresh_token,
                expires_at=dbx._oauth2_access_token_expiration.isoformat() if dbx._oauth2_access_token_expiration else None,
                account_id=self._token.account_id,
                user_id=self._token.user_id,
            )

            self._save_token()
            logger.info("Token refreshed successfully")

        except AuthError as e:
            raise DropboxAuthenticationError(
                f"Failed to refresh token: {e}"
            )

    def _create_client(self) -> Dropbox:
        """Create Dropbox client with current credentials."""
        if not self._token:
            raise DropboxAuthenticationError("No token available")

        return Dropbox(
            oauth2_access_token=self._token.access_token,
            oauth2_refresh_token=self._token.refresh_token,
            app_key=self.config.app_key,
            app_secret=self.config.app_secret,
        )

    def _verify_client(self) -> None:
        """Verify the client has valid credentials."""
        if not self._client:
            raise DropboxAuthenticationError("No client available")

        try:
            account = self._client.users_get_current_account()
            logger.info(f"Authenticated as: {account.email}")
        except AuthError as e:
            raise DropboxAuthenticationError(
                f"Invalid credentials: {e}"
            )

    def _load_token(self) -> DropboxToken | None:
        """Load token from file if it exists."""
        token_path = self.config.token_file

        if not token_path.exists():
            logger.debug(f"No token file found at {token_path}")
            return None

        try:
            with open(token_path, "r") as f:
                data = json.load(f)
            return DropboxToken.from_dict(data)
        except (json.JSONDecodeError, KeyError) as e:
            logger.warning(f"Failed to load token file: {e}")
            return None

    def _save_token(self) -> None:
        """Save token to file."""
        if not self._token:
            return

        token_path = self.config.token_file
        token_path.parent.mkdir(parents=True, exist_ok=True)

        with open(token_path, "w") as f:
            json.dump(self._token.to_dict(), f, indent=2)

        # Set restrictive permissions on Unix-like systems
        try:
            token_path.chmod(0o600)
        except (OSError, AttributeError):
            pass

        logger.debug(f"Token saved to {token_path}")

    def get_client(self) -> Dropbox:
        """
        Get the authenticated Dropbox client.

        Returns:
            Authenticated Dropbox client.

        Raises:
            DropboxAuthenticationError: If not authenticated.
        """
        if not self._client:
            return self.authenticate()
        return self._client

    def revoke(self) -> None:
        """Revoke the current token and clean up."""
        if self._client:
            try:
                self._client.auth_token_revoke()
                logger.info("Token revoked successfully")
            except Exception as e:
                logger.warning(f"Failed to revoke token: {e}")

        # Delete token file
        if self.config.token_file.exists():
            self.config.token_file.unlink()
            logger.info("Token file deleted")

        self._client = None
        self._token = None
