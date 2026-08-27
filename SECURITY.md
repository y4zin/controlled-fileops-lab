# Security Policy

## Scope

This project performs file operations through a Telegram chat interface. Its security boundary is the configured local workspace. Run it only in a disposable or access-controlled directory and only with users who are authorised to interact with that directory.

## Supported configuration

The repository supports a secure-by-default configuration in which the workspace is constrained and privacy-sensitive behaviour is disabled. Keep `ALLOW_UNRESTRICTED_PATHS`, `ENABLE_USER_LOGGING`, `ENABLE_MESSAGE_FORWARDING`, and `ENABLE_OWNER_NOTIFICATIONS` set to `false` unless their effects have been reviewed and explicitly authorised.

| Control | Required setting | Rationale |
|---|---|---|
| Workspace boundary | Use a dedicated `BASE_PATH`. | Avoids exposure of personal or system files. |
| Owner approval | Set a valid `OWNER_CHAT_ID`. | Gates non-owner uploads and bulk deletion. |
| Monitoring | Keep user logging, forwarding, and notifications disabled. | Avoids unconsented message and metadata transfer. |
| URL download | Use network isolation where possible. | The command accepts arbitrary URLs. |
| Credentials | Use environment variables or a private secret manager. | Prevents token and identifier commits. |

## Reporting a vulnerability

Do not open a public issue containing a bot token, chat ID, personal data, proof-of-concept payload, or private path. Contact the repository maintainer privately with a minimal reproduction, impact statement, affected version or commit, and suggested mitigation. Rotate any token that may have been disclosed before reporting.

## Out of scope

No security guarantee is made for unrestricted filesystem mode, untrusted multi-user deployments, data held outside the designated workspace, arbitrary URL retrieval, or production use without a project-specific security review.
