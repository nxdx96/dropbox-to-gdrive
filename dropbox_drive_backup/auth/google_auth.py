"""
Google Drive OAuth2 authentication handler.

Handles the complete OAuth2 Installed App flow for Google Drive API access,
including token refresh and secure storage.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build, Resource

from ..config import GoogleDriveConfig
from ..utils.exceptions import GoogleAuthenticationError

logger = logging.getLogger(__name__)


# Default scopes for Google Drive access
DEFAULT_SCOPES = [
    "https://www.googleapis.com/auth/drive.file",  # Access files created by app
    "https://www.googleapis.com/auth/drive",       # Full Drive access
]


class GoogleDriveAuthenticator:
    """
    Handles Google Drive OAuth2 authentication using Installed App flow.

    Supports:
    - Interactive OAuth2 flow for new authorization
    - Token refresh for existing sessions
    - Secure token storage and retrieval
    """

    def __init__(self, config: GoogleDriveConfig) -> None:
        """
        Initialize the Google Drive authenticator.

        Args:
            config: Google Drive configuration with app credentials.
        """
        self.config = config
        self._credentials: Credentials | None = None
        self._service: Resource | None = None

    def authenticate(self) -> Resource:
        """
        Authenticate with Google Drive and return a service client.

        Attempts to:
        1. Use existing valid token from file
        2. Refresh expired token
        3. Initiate new OAuth2 flow if needed

        Returns:
            Authenticated Google Drive API service.

        Raises:
            GoogleAuthenticationError: If authentication fails.
        """
        logger.info("Authenticating with Google Drive...")

        # Try to load existing credentials
        self._credentials = self._load_credentials()

        if self._credentials and self._credentials.valid:
            logger.info("Using existing Google Drive authentication")
            self._service = self._build_service()
            return self._service

        if self._credentials and self._credentials.expired and self._credentials.refresh_token:
            logger.info("Access token expired, refreshing...")
            try:
                self._credentials.refresh(Request())
                self._save_credentials()
                logger.info("Token refreshed successfully")
            except Exception as e:
                logger.warning(f"Failed to refresh token: {e}")
                self._credentials = None

        # Need new authorization
        if not self._credentials or not self._credentials.valid:
            logger.info("Starting new OAuth2 authorization flow...")
            self._authorize()

        # Build service
        self._service = self._build_service()
        self._verify_service()

        logger.info("Google Drive authentication successful")
        return self._service

    def _authorize(self) -> None:
        """
        Run the interactive OAuth2 authorization flow.

        Opens browser for user authorization using Installed App flow.
        """
        credentials_file = self.config.credentials_file

        if not credentials_file.exists():
            raise GoogleAuthenticationError(
                f"Google credentials file not found: {credentials_file}\n"
                "Please download OAuth2 credentials from Google Cloud Console:\n"
                "1. Go to https://console.cloud.google.com/apis/credentials\n"
                "2. Create or select a project\n"
                "3. Create OAuth 2.0 Client ID (Desktop application)\n"
                "4. Download the JSON file and save as 'credentials.json'"
            )

        try:
            # Create flow from client secrets file
            flow = InstalledAppFlow.from_client_secrets_file(
                str(credentials_file),
                scopes=self.config.scopes or DEFAULT_SCOPES,
            )

            print("\n" + "=" * 60)
            print("GOOGLE DRIVE AUTHORIZATION REQUIRED")
            print("=" * 60)
            print("\nA browser window will open for Google authentication.")
            print("Please sign in and grant the requested permissions.")
            print("=" * 60 + "\n")

            # Run local server flow (opens browser automatically)
            self._credentials = flow.run_local_server(
                port=0,  # Use any available port
                open_browser=True,
                prompt="consent",  # Always show consent screen
            )

            self._save_credentials()
            print("\nAuthorization successful! Token saved.")

        except FileNotFoundError:
            raise GoogleAuthenticationError(
                f"Credentials file not found: {credentials_file}"
            )
        except json.JSONDecodeError as e:
            raise GoogleAuthenticationError(
                f"Invalid credentials file format: {e}"
            )
        except Exception as e:
            raise GoogleAuthenticationError(
                f"Failed to complete OAuth2 flow: {e}"
            )

    def _build_service(self) -> Resource:
        """Build Google Drive API service."""
        if not self._credentials:
            raise GoogleAuthenticationError("No credentials available")

        try:
            return build(
                "drive",
                "v3",
                credentials=self._credentials,
                cache_discovery=False,  # Avoid cache issues
            )
        except Exception as e:
            raise GoogleAuthenticationError(
                f"Failed to build Google Drive service: {e}"
            )

    def _verify_service(self) -> None:
        """Verify the service has valid credentials by making a test call."""
        if not self._service:
            raise GoogleAuthenticationError("No service available")

        try:
            about = self._service.about().get(fields="user").execute()
            user = about.get("user", {})
            email = user.get("emailAddress", "Unknown")
            logger.info(f"Authenticated as: {email}")
        except Exception as e:
            raise GoogleAuthenticationError(
                f"Failed to verify Google Drive credentials: {e}"
            )

    def _load_credentials(self) -> Credentials | None:
        """Load credentials from token file if it exists."""
        token_path = self.config.token_file

        if not token_path.exists():
            logger.debug(f"No token file found at {token_path}")
            return None

        try:
            return Credentials.from_authorized_user_file(
                str(token_path),
                scopes=self.config.scopes or DEFAULT_SCOPES,
            )
        except Exception as e:
            logger.warning(f"Failed to load token file: {e}")
            return None

    def _save_credentials(self) -> None:
        """Save credentials to token file."""
        if not self._credentials:
            return

        token_path = self.config.token_file
        token_path.parent.mkdir(parents=True, exist_ok=True)

        with open(token_path, "w") as f:
            f.write(self._credentials.to_json())

        # Set restrictive permissions on Unix-like systems
        try:
            token_path.chmod(0o600)
        except (OSError, AttributeError):
            pass

        logger.debug(f"Credentials saved to {token_path}")

    def get_service(self) -> Resource:
        """
        Get the authenticated Google Drive service.

        Returns:
            Authenticated Google Drive API service.

        Raises:
            GoogleAuthenticationError: If not authenticated.
        """
        if not self._service:
            return self.authenticate()
        return self._service

    def get_credentials(self) -> Credentials:
        """
        Get the current credentials.

        Returns:
            Google OAuth2 credentials.

        Raises:
            GoogleAuthenticationError: If not authenticated.
        """
        if not self._credentials:
            self.authenticate()
        if not self._credentials:
            raise GoogleAuthenticationError("No credentials available")
        return self._credentials

    def revoke(self) -> None:
        """Revoke the current credentials and clean up."""
        if self._credentials:
            try:
                import requests
                requests.post(
                    "https://oauth2.googleapis.com/revoke",
                    params={"token": self._credentials.token},
                    headers={"content-type": "application/x-www-form-urlencoded"},
                )
                logger.info("Token revoked successfully")
            except Exception as e:
                logger.warning(f"Failed to revoke token: {e}")

        # Delete token file
        if self.config.token_file.exists():
            self.config.token_file.unlink()
            logger.info("Token file deleted")

        self._credentials = None
        self._service = None

    def get_storage_quota(self) -> dict[str, Any]:
        """
        Get current Google Drive storage quota information.

        Returns:
            Dictionary with quota information.
        """
        service = self.get_service()

        try:
            about = service.about().get(
                fields="storageQuota, user"
            ).execute()

            quota = about.get("storageQuota", {})
            return {
                "limit": int(quota.get("limit", 0)),
                "usage": int(quota.get("usage", 0)),
                "usage_in_drive": int(quota.get("usageInDrive", 0)),
                "usage_in_drive_trash": int(quota.get("usageInDriveTrash", 0)),
                "remaining": int(quota.get("limit", 0)) - int(quota.get("usage", 0)),
            }
        except Exception as e:
            logger.error(f"Failed to get storage quota: {e}")
            return {}
