# Controlled FileOps Lab

> **Research prototype for approval-gated remote file operations through a Telegram bot interface.**

`Controlled FileOps Lab` is a single-process Python prototype for studying how a chat interface can expose constrained filesystem navigation, upload approval, file delivery, archive creation, metadata inspection, and operator-controlled deletion. It uses `python-telegram-bot`, an asynchronous Python interface to the Telegram Bot API.[1]

The prototype starts with a workspace root selected at launch. In its default configuration, filesystem navigation is restricted to that root. Uploads from accounts other than the configured owner are retained in a temporary directory until the owner accepts or rejects them. The bot accepts Telegram updates over long polling; the Telegram Bot API treats the bot token as an authentication secret and it must not be committed to source control.[2]

## Research scope

This repository is intended for **local, controlled, and consent-based experimentation**. It is not a multi-tenant file service and is not appropriate for exposure to untrusted users or production data without a separate security review. The implementation maintains in-memory request state only; pending approvals and navigation state do not survive a process restart.

| Capability | Behaviour | Default security posture |
|---|---|---|
| Workspace navigation | Lists files and folders, with local and root-level recursive search. | Constrained to the selected workspace root. |
| File actions | Sends files, displays metadata, renames, copies, moves, and deletes selected items. | Filename inputs are reduced to basenames. |
| Upload approval | Receives media and documents into a temporary directory. | Non-owner uploads require owner approval. |
| Bulk deletion | Requests approval before deleting files in the active folder. | Owner approval is required. |
| Optional monitoring | Can forward messages and notify the owner about new users. | Disabled unless explicitly enabled through environment variables. |
| URL download | Downloads a resource supplied to `/download`. | Available only to users who can use the bot; no URL allowlist is implemented. |

## Prerequisites

The project requires **Python 3.10 or newer**, a Telegram bot token, and the two third-party packages listed in `requirements.txt`. The selected workspace, temporary upload directory, and user log location must be writable by the account running the process. The upstream `python-telegram-bot` project documents installation with `pip` and publishes its current compatibility guidance in its official documentation.[1]

| Requirement | Purpose |
|---|---|
| Python 3.10+ | Runs the asynchronous bot process. |
| A Telegram bot token | Authenticates the bot to the Telegram Bot API. |
| A Telegram owner chat ID | Identifies the account permitted to approve requests. |
| Writable local storage | Stores the selected workspace, temporary files, and optional user log. |
| Network access to Telegram | Required for long polling and file transfer. |

## Installation

Create an isolated virtual environment, install dependencies, and prepare environment variables. Do not place secrets in the source file.

```bash
# 1. Clone after publication, then enter the repository.
git clone https://github.com/y4zin/controlled-fileops-lab.git
cd controlled-fileops-lab

# 2. Create and activate a virtual environment.
python3 -m venv .venv
source .venv/bin/activate

# 3. Install the required packages.
pip install --upgrade pip
pip install -r requirements.txt

# 4. Create your local configuration.
cp .env.example .env
```

Edit `.env` with a real bot token and owner chat ID. Keep `.env` private; the repository `.gitignore` excludes it. Load the variables into the shell that will run the bot:

```bash
set -a
source .env
set +a
```

The standard Telegram workflow creates a bot token through `@BotFather`. Telegram states that the token authenticates the bot and must be handled as a password-equivalent secret.[2]

## Configuration

| Variable | Required | Default | Function |
|---|---:|---|---|
| `TELEGRAM_BOT_TOKEN` | Yes | `YOUR_API_KEY_HERE` | Telegram bot authentication token. |
| `OWNER_CHAT_ID` | Yes | `0` | Owner account authorised to approve upload and delete-all requests. |
| `BASE_PATH` | No | `./workspace` | Root used by standard workspace mode. |
| `RESTRICTED_BASE_PATH` | No | `./workspace/restricted` | Root used by restricted workspace mode. |
| `TEMP_DIR` | No | `./temp_uploads` | Temporary storage for pending uploads. |
| `LOG_FILE` | No | `./users_log.txt` | Destination for the optional local user event log. |
| `ENABLE_USER_LOGGING` | No | `false` | Enables local user metadata logging only when set to `true`. |
| `ENABLE_MESSAGE_FORWARDING` | No | `false` | Enables forwarding incoming messages to the owner only when set to `true`. |
| `ENABLE_OWNER_NOTIFICATIONS` | No | `false` | Enables new-user metadata notifications only when set to `true`. |
| `ALLOW_UNRESTRICTED_PATHS` | No | `false` | Permits navigation above the workspace root when set to `true`; not recommended. |

## Usage

Start the bot from the same shell in which the configuration variables were loaded.

```bash
python controlled_fileops_bot.py
```

The process prompts for a workspace profile. Select `1` for the standard workspace or `2` for the restricted workspace. In either profile, the default configuration constrains navigation to the selected root. The process then begins long polling.

Send `/start` to initialise a session. The command interface includes `/help`, `/add`, `/newfile`, and `/download <URL>`. Most file operations are available through inline buttons. The configured owner may approve or reject pending uploads and bulk-deletion requests through the same chat interface.

## Security model and operational limits

The repository contains no hardcoded bot token, owner chat ID, service marker, or upload marker from the supplied source. Runtime secrets and identifiers are obtained through environment variables. The sanitised source preserves the source file's **1,059-line count** while replacing sensitive constants and retaining every line position.

Do not enable user logging, message forwarding, or owner notifications unless every participant has been informed and has consented. When `ENABLE_USER_LOGGING=true`, the implementation writes user identifiers and display names to `LOG_FILE` after `/start`. Retain and protect that log only as long as operationally necessary. The `/download` command retrieves an arbitrary user-supplied URL; deploy only in an isolated environment with outbound-network controls if this command is needed.

| Risk area | Existing control | Required operational control |
|---|---|---|
| Secret exposure | Token and owner ID are environment-configured. | Store `.env` outside version control and rotate tokens if exposed. |
| Filesystem traversal | Default navigation is root-constrained; submitted names are basenames. | Use a dedicated, non-sensitive workspace. Keep unrestricted mode disabled. |
| Monitoring privacy | User logging, forwarding, and notifications are opt-in. | Obtain explicit consent before enabling any of these variables. |
| Download abuse | No in-code URL allowlist or content validation. | Use egress filtering and an isolated workspace. |
| Destructive actions | Selected deletion is confirmed; bulk deletion requires owner approval. | Test only with disposable data and restrict bot access. |
| Availability | State is in memory and transfer sizes depend on the platform. | Treat restarts as state resets and monitor disk capacity. |

## Repository layout

```text
controlled-fileops-lab/
├── controlled_fileops_bot.py  # Sanitised application source; 1,059 lines
├── repository_checks.py       # Static release checks
├── requirements.txt           # Runtime dependencies
├── .env.example               # Safe configuration template
├── .gitignore                 # Local secrets and runtime artefacts
├── SECURITY.md                # Security boundary and disclosure guidance
├── README.md                  # Installation and operating documentation
└── LICENSE                    # MIT license template pending publisher attribution
```

## Verification

Run the included static release check before each publication. It parses the source, checks the fixed line count, verifies the environment-based token and owner-ID configuration, and rejects targeted markers and common high-risk secret patterns.

```bash
python repository_checks.py
```

## Release and licensing

The publisher must confirm that they hold the necessary rights to release this code and may apply the selected licence. The included MIT licence template uses the placeholder `Repository Owner`; replace it with the authorised rights holder before public publication. Do not remove valid third-party notices or represent code as exclusively authored when the release rights are not established.

## References

[1] [python-telegram-bot documentation](https://docs.python-telegram-bot.org/)

[2] [Telegram Bot API tutorial: token handling](https://core.telegram.org/bots/tutorial)
