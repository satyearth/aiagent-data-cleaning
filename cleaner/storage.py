"""Bounded local conversation history storage. Never persists datasets, rows, or secrets."""

from __future__ import annotations

import json
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

STATE_PATH = Path(__file__).resolve().parents[1] / ".cleaner_state.json"
MAX_CHATS = 12
MAX_MESSAGES = 60
MAX_MESSAGE_CHARS = 4000


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def make_chat(title: str = "New chat") -> dict[str, Any]:
    return {
        "id": uuid.uuid4().hex[:12],
        "title": title[:48],
        "created_at": _now_iso(),
        "updated_at": _now_iso(),
        "messages": [],
        "dataset_label": None,
        "dataset_shape": None,
        "had_dataset": False,
    }


def load_state(path: Path | None = None) -> dict[str, Any]:
    target = path or STATE_PATH
    if not target.is_file():
        return {"theme": "light", "active_id": None, "chats": []}
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {"theme": "light", "active_id": None, "chats": []}
    except (OSError, ValueError):
        return {"theme": "light", "active_id": None, "chats": []}
    theme = raw.get("theme", "light")
    if theme not in ("light", "dark"):
        theme = "light"
    chats: list[dict[str, Any]] = []
    for item in (raw.get("chats") or [])[:MAX_CHATS]:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        msgs = []
        for m in (item.get("messages") or [])[-MAX_MESSAGES:]:
            if isinstance(m, dict) and m.get("role") in ("user", "assistant"):
                msgs.append(
                    {
                        "role": m["role"],
                        "text": str(m.get("text", ""))[:MAX_MESSAGE_CHARS],
                    }
                )
        chats.append(
            {
                "id": str(item["id"])[:32],
                "title": str(item.get("title", "Chat"))[:48],
                "created_at": str(item.get("created_at", _now_iso())),
                "updated_at": str(item.get("updated_at", _now_iso())),
                "messages": msgs,
                "dataset_label": None,
                "dataset_shape": None,
                "had_dataset": bool(item.get("had_dataset") or item.get("dataset_label")),
            }
        )
    active_id = raw.get("active_id")
    if not any(c["id"] == active_id for c in chats):
        active_id = chats[0]["id"] if chats else None
    return {"theme": theme, "active_id": active_id, "chats": chats}


def save_state(
    theme: str,
    active_id: str | None,
    chats: list[dict[str, Any]],
    path: Path | None = None,
) -> None:
    target = path or STATE_PATH
    bounded = []
    for item in chats[-MAX_CHATS:]:
        msgs = [
            {"role": m["role"], "text": str(m["text"])[:MAX_MESSAGE_CHARS]}
            for m in item.get("messages", [])[-MAX_MESSAGES:]
            if m.get("role") in ("user", "assistant")
        ]
        bounded.append(
            {
                "id": str(item["id"])[:32],
                "title": str(item.get("title", "Chat"))[:48],
                "created_at": str(item.get("created_at", _now_iso())),
                "updated_at": str(item.get("updated_at", _now_iso())),
                "messages": msgs,
                "had_dataset": bool(item.get("had_dataset") or item.get("dataset_label")),
            }
        )
    payload = {
        "theme": theme if theme in ("light", "dark") else "light",
        "active_id": active_id,
        "chats": bounded,
    }
    text = json.dumps(payload, ensure_ascii=True, indent=2) + "\n"
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        "w", encoding="utf-8", dir=target.parent, prefix=".cleaner_state.", delete=False
    ) as tmp:
        tmp.write(text)
        tmp_path = Path(tmp.name)
    try:
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
