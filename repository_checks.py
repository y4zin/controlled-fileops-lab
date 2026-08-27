from __future__ import annotations

import ast
import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
SOURCE = PROJECT_ROOT / "controlled_fileops_bot.py"
EXPECTED_LINES = 1059
FORBIDDEN_PATTERNS = {
    "legacy bot token": r"8952771680:AAEPOY9Qq1kQJ0psMrOEZRdptWnPF5YSiUc",
    "Telegram bot token": r"\b[0-9]{8,12}:[A-Za-z0-9_-]{30,}\b",
    "legacy owner id": r"8594147037",
    "targeted service marker": r"(?i)manus\s*ai",
    "targeted upload marker": r"(?i)comet",
    "AWS access key": r"AKIA[0-9A-Z]{16}",
    "private key block": r"BEGIN [A-Z ]+PRIVATE KEY",
    "non-English source content": r"[\u0600-\u06FF]",
}


def main() -> None:
    source_text = SOURCE.read_text(encoding="utf-8")
    ast.parse(source_text, filename=str(SOURCE))
    line_count = len(source_text.splitlines())
    if line_count != EXPECTED_LINES:
        raise SystemExit(f"line-count check failed: {line_count} != {EXPECTED_LINES}")
    failures = [
        label for label, pattern in FORBIDDEN_PATTERNS.items()
        if re.search(pattern, source_text)
    ]
    if failures:
        raise SystemExit("forbidden content found: " + ", ".join(failures))
    if 'os.getenv("TELEGRAM_BOT_TOKEN", "YOUR_API_KEY_HERE")' not in source_text:
        raise SystemExit("token placeholder configuration missing")
    if 'os.getenv("OWNER_CHAT_ID", "0")' not in source_text:
        raise SystemExit("owner identifier configuration missing")
    print("Repository checks passed.")


if __name__ == "__main__":
    main()
