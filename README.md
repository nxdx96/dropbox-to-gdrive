# Dropbox to Google Drive Backup

A production-quality Python application for migrating and backing up photos and videos from Dropbox to Google Drive. Designed for large-scale personal backups (multiple terabytes), with reliability, resumability, and long-running execution in mind.

## Features

- **OAuth2 Authentication** for both Dropbox and Google Drive
- **Resumable Uploads** with chunked transfer for large files
- **SQLite Checkpoint Database** for crash recovery and duplicate detection
- **Concurrent Processing** with configurable worker count
- **Progress Tracking** with tqdm progress bars
- **Intelligent Filtering** for photos and videos (JPG, PNG, HEIC, MP4, MOV, etc.)
- **Folder Structure Preservation** - maintains Dropbox hierarchy in Google Drive
- **Exponential Backoff** for rate limit and transient error handling
- **Dry-Run Mode** to preview operations without making changes
- **Content Hash Verification** for data integrity

## Supported File Types

### Images
- JPEG/JPG, PNG, GIF, HEIC/HEIF
- BMP, TIFF, WebP
- RAW formats: CR2, NEF, ARW, DNG, ORF, RW2

### Videos
- MP4, MOV, AVI, WEBM, MKV
- M4V, WMV, FLV, 3GP
- MPEG, MTS, M2TS

## Requirements

- Python 3.12+
- Dropbox account with API access
- Google Cloud project with Drive API enabled
- Sufficient Google Drive storage quota

## Installation

1. **Clone the repository:**
   ```bash
   git clone https://github.com/yourusername/dropbox-drive-backup.git
   cd dropbox-drive-backup
   ```

2. **Create a virtual environment:**
   ```bash
   python -m venv venv
   source venv/bin/activate  # On Windows: venv\Scripts\activate
   ```

3. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

4. **Copy environment template:**
   ```bash
   cp .env.example .env
   ```

## Configuration

### Dropbox API Setup

1. Go to the [Dropbox App Console](https://www.dropbox.com/developers/apps)

2. Click **"Create app"**

3. Choose settings:
   - **API**: Scoped access
   - **Access type**: Full Dropbox (to access all files)
   - **Name**: Choose a unique name (e.g., "My Backup Tool")

4. In your app settings, go to **Permissions** tab and enable:
   - `files.metadata.read`
   - `files.content.read`
   - `account_info.read`

5. Click **"Submit"** to save permissions

6. Go to **Settings** tab and copy:
   - **App key** → `DROPBOX_APP_KEY` in `.env`
   - **App secret** → `DROPBOX_APP_SECRET` in `.env`

### Google Drive API Setup

1. Go to [Google Cloud Console](https://console.cloud.google.com/)

2. Create a new project or select an existing one

3. Enable the **Google Drive API**:
   - Go to "APIs & Services" → "Library"
   - Search for "Google Drive API"
   - Click **Enable**

4. Configure **OAuth consent screen**:
   - Go to "APIs & Services" → "OAuth consent screen"
   - Choose "External" user type (for personal use)
   - Fill in app name, user support email, and developer email
   - Add scopes: `https://www.googleapis.com/auth/drive`
   - Add your email as a test user

5. Create **OAuth 2.0 credentials**:
   - Go to "APIs & Services" → "Credentials"
   - Click "Create Credentials" → "OAuth client ID"
   - Choose "Desktop app"
   - Download the JSON file
   - Save as `credentials.json` in the project directory

6. Update `.env`:
   ```
   GOOGLE_CREDENTIALS_FILE=credentials.json
   ```

### Environment Variables

Edit your `.env` file:

```env
# Dropbox
DROPBOX_APP_KEY=your_app_key
DROPBOX_APP_SECRET=your_app_secret

# Google Drive
GOOGLE_CREDENTIALS_FILE=credentials.json

# Migration settings
DROPBOX_ROOT=/                    # Starting folder in Dropbox
GDRIVE_BACKUP_FOLDER=Dropbox Backup  # Destination folder name
MAX_WORKERS=4                     # Concurrent uploads (1-10)
MAX_FILE_SIZE_GB=0                # 0 = no limit
```

## Usage

### Basic Migration

```bash
# Migrate entire Dropbox
python -m dropbox_drive_backup

# Migrate specific folder
python -m dropbox_drive_backup --dropbox-root "/Camera Uploads"

# Migrate with custom destination folder
python -m dropbox_drive_backup --gdrive-folder "Photos Backup"
```

### Resume and Recovery

```bash
# Resume interrupted migration (default behavior)
python -m dropbox_drive_backup --resume

# Start fresh, ignoring checkpoint
python -m dropbox_drive_backup --fresh

# Reset failed files for retry
python -m dropbox_drive_backup --reset-failed
```

### Dry Run

```bash
# Preview what would be done
python -m dropbox_drive_backup --dry-run
```

### Performance Tuning

```bash
# Use more workers (faster, but watch rate limits)
python -m dropbox_drive_backup --workers 8

# Adjust chunk size for uploads (MB)
python -m dropbox_drive_backup --chunk-size 10
```

### Status and Monitoring

```bash
# Check migration status
python -m dropbox_drive_backup --status

# Show storage quota
python -m dropbox_drive_backup --quota

# Verbose logging
python -m dropbox_drive_backup --verbose

# Log to file
python -m dropbox_drive_backup --log-file migration.log
```

### All Options

```
usage: python -m dropbox_drive_backup [OPTIONS]

Options:
  --dropbox-root PATH      Dropbox folder to migrate from (default: /)
  --gdrive-folder NAME     Google Drive folder name for backup
  --resume                 Resume from last checkpoint (default)
  --fresh                  Start fresh, ignoring existing checkpoint
  --dry-run                Show what would be done without changes
  --workers N              Number of concurrent workers (default: 4)
  --chunk-size MB          Upload chunk size in MB (default: 5)
  --max-size GB            Maximum file size to migrate in GB
  --db PATH                Path to checkpoint database
  --verbose, -v            Enable verbose logging
  --log-file PATH          Write logs to file
  --status                 Show migration status and exit
  --reset-failed           Reset failed files for retry
  --quota                  Show storage quota and exit
  --env-file PATH          Path to .env file
```

## Running Large-Scale Migrations (Terabytes of Data)

### Preparation

1. **Check storage quotas:**
   ```bash
   python -m dropbox_drive_backup --quota
   ```

2. **Estimate migration size:**
   - Use Dropbox web interface to check folder sizes
   - Ensure Google Drive has sufficient space

3. **Start with dry-run:**
   ```bash
   python -m dropbox_drive_backup --dry-run --dropbox-root "/Camera Uploads"
   ```

### Recommended Settings for Large Migrations

```bash
# Conservative settings for reliability
python -m dropbox_drive_backup \
    --workers 4 \
    --chunk-size 5 \
    --log-file migration.log \
    --verbose
```

### Running Long Migrations

1. **Use a stable connection** - Ethernet preferred over WiFi

2. **Run in a terminal multiplexer** (tmux/screen) for remote servers:
   ```bash
   tmux new -s migration
   python -m dropbox_drive_backup
   # Detach with Ctrl+B, D
   # Reattach with: tmux attach -t migration
   ```

3. **On Windows, use Task Scheduler** for automatic restart on reboot

4. **Monitor progress:**
   ```bash
   # In another terminal
   python -m dropbox_drive_backup --status
   ```

### Handling Interruptions

The migration can be safely interrupted with `Ctrl+C`. The checkpoint database ensures:

- Files already uploaded won't be re-uploaded
- Partial uploads can be resumed (if within Google's session window)
- Failed files are tracked and can be retried

To resume after interruption:
```bash
python -m dropbox_drive_backup --resume
```

### Recovering from Failures

```bash
# Check current status
python -m dropbox_drive_backup --status

# Reset failed files for retry
python -m dropbox_drive_backup --reset-failed

# Resume migration
python -m dropbox_drive_backup --resume
```

## Google Drive Quota Considerations

### Free Google Account
- **15 GB** shared across Gmail, Drive, and Photos
- Consider upgrading to Google One for larger backups

### Google One Plans
- 100 GB: $1.99/month
- 200 GB: $2.99/month
- 2 TB: $9.99/month

### Quota Exceeded
If you hit the quota limit:

1. The migration will pause with an error message
2. Upgrade your Google storage plan
3. Resume the migration:
   ```bash
   python -m dropbox_drive_backup --resume
   ```

### API Rate Limits
Google Drive API has rate limits:
- 12,000 queries per minute per user
- 750 GB upload per day per user

The tool handles rate limits automatically with exponential backoff.

## SQLite Checkpoint Schema

The checkpoint database (`checkpoint.db`) stores:

```sql
-- File tracking
CREATE TABLE files (
    id INTEGER PRIMARY KEY,
    dropbox_path TEXT UNIQUE,
    dropbox_id TEXT,
    dropbox_content_hash TEXT,
    file_name TEXT,
    file_size INTEGER,
    mime_type TEXT,
    google_drive_id TEXT,
    status TEXT,  -- pending, in_progress, completed, failed, skipped
    error_message TEXT,
    retry_count INTEGER,
    created_at TEXT,
    updated_at TEXT,
    completed_at TEXT
);

-- Folder cache
CREATE TABLE folders (
    id INTEGER PRIMARY KEY,
    dropbox_path TEXT UNIQUE,
    google_drive_id TEXT
);

-- Metadata
CREATE TABLE migration_metadata (
    key TEXT PRIMARY KEY,
    value TEXT
);
```

## Project Structure

```
dropbox_drive_backup/
├── __init__.py
├── main.py              # CLI entry point
├── config.py            # Configuration management
├── auth/
│   ├── dropbox_auth.py  # Dropbox OAuth2 handler
│   └── google_auth.py   # Google OAuth2 handler
├── services/
│   ├── dropbox_service.py    # Dropbox API operations
│   └── google_drive_service.py  # Google Drive API operations
├── database/
│   ├── models.py        # Data models
│   └── checkpoint.py    # SQLite checkpoint database
├── migration/
│   ├── file_filter.py   # File type filtering
│   └── migrator.py      # Main migration orchestration
├── utils/
│   ├── exceptions.py    # Custom exceptions
│   ├── retry.py         # Retry with backoff
│   ├── hashing.py       # File hashing utilities
│   └── logging_config.py # Logging setup
└── tests/
    ├── conftest.py      # Pytest fixtures
    ├── test_checkpoint.py
    ├── test_file_filter.py
    ├── test_retry.py
    └── test_hashing.py
```

## Development

### Running Tests

```bash
# Run all tests
pytest

# Run with coverage
pytest --cov=dropbox_drive_backup --cov-report=html

# Run specific test file
pytest dropbox_drive_backup/tests/test_checkpoint.py

# Run with verbose output
pytest -v
```

### Type Checking

```bash
mypy dropbox_drive_backup
```

### Linting

```bash
ruff check dropbox_drive_backup
ruff format dropbox_drive_backup
```

## Troubleshooting

### Authentication Issues

**Dropbox: "Invalid authorization code"**
- The authorization code expires quickly - use it immediately
- Make sure you're copying the entire code

**Google: "Access blocked: This app's request is invalid"**
- Ensure OAuth consent screen is configured
- Add your email as a test user (for external apps)

### Rate Limiting

**"Rate limit exceeded"**
- Reduce `--workers` count (try 2-3)
- The tool automatically waits and retries
- Very large migrations may take multiple days

### "Quota exceeded"

- Check your Google Drive storage plan
- Run `--quota` to see current usage
- Upgrade storage or delete existing files

### Slow Performance

- Try increasing `--workers` (up to 8-10)
- Ensure stable internet connection
- Large files (>100MB) naturally take longer

### Database Issues

```bash
# Check database integrity
sqlite3 checkpoint.db "PRAGMA integrity_check;"

# Vacuum to optimize
sqlite3 checkpoint.db "VACUUM;"
```

## Security Notes

- API credentials are stored locally in token files
- Token files have restricted permissions (600 on Unix)
- Never commit `.env`, `credentials.json`, or `*_token.json` to version control
- Review the `.gitignore` file to ensure sensitive files are excluded

## License

MIT License - see LICENSE file for details.

## Contributing

1. Fork the repository
2. Create a feature branch
3. Add tests for new functionality
4. Ensure all tests pass
5. Submit a pull request

## Support

For issues and feature requests, please open an issue on GitHub.
