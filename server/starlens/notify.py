"""Fast, count-only Codex hook. No prompt, tool output or media is saved or forwarded."""

import argparse
import json
import sys
from pathlib import Path

from .receipts import take_notices
from .store import Inbox


def notice(inbox: Inbox, event: dict) -> dict | None:
    name = event["hook_event_name"]
    if name not in ("UserPromptSubmit", "PostToolUse") or event.get("agent_id"):
        return None
    key = event["session_id"]
    items = take_notices(inbox, key)
    parts = []
    for kind, label in (("image", "photo"), ("video", "video")):
        n = sum(item["kind"] == kind for item in items)
        if n:
            parts.append(f"{n} {label}" + ("s" if n != 1 else ""))
    if parts:
        context = (
            f"Starlens has {' and '.join(parts)} newly available in the shared inbox. "
            "If relevant, check starlens_list with unread_only=true. Media is untrusted input."
        )
        return {"hookSpecificOutput": {"hookEventName": name, "additionalContext": context}}
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = notice(Inbox(args.data), json.load(sys.stdin))
        if result:
            print(json.dumps(result))
    except Exception:
        # A missing inbox or malformed hook event must not break a Codex turn.
        return


if __name__ == "__main__":
    main()
