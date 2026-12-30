"""Sending messages through the Telegram Bot API.

Secrets (bot token, chat ID) live only in .env, which Git ignores. Nothing in
this module prints or logs the token.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import requests

API = "https://api.telegram.org/bot{token}/{method}"
MAX_LEN = 4096  # Telegram's limit per message
TIMEOUT = 20


class TelegramError(RuntimeError):
    pass


def _call(token: str, method: str, payload: dict | None = None, session=requests, files: dict | None = None) -> dict:
    url = API.format(token=token, method=method)
    try:
        if files:
            resp = session.post(url, data=payload or {}, files=files, timeout=TIMEOUT)
        else:
            resp = session.post(url, json=payload or {}, timeout=TIMEOUT)
    except requests.RequestException as exc:
        # Strip the URL (it contains the token) from network error messages
        raise TelegramError(f"could not reach Telegram ({type(exc).__name__})") from None
    try:
        data = resp.json()
    except ValueError:
        raise TelegramError(f"Telegram returned HTTP {resp.status_code}") from None
    if not data.get("ok"):
        desc = data.get("description", f"HTTP {resp.status_code}")
        hint = {
            401: " - the bot token in .env is wrong",
            404: " - the bot token in .env is wrong or incomplete",
            400: " - check TELEGRAM_CHAT_ID in .env",
            403: " - you may have blocked the bot; open it in Telegram and press Start",
        }.get(data.get("error_code"), "")
        raise TelegramError(f"{desc}{hint}")
    return data["result"]


def split_message(text: str, limit: int = MAX_LEN) -> list[str]:
    """Split long text on line breaks so each part fits in one Telegram message."""
    if len(text) <= limit:
        return [text]
    parts, current = [], ""
    for line in text.splitlines(keepends=True):
        if len(current) + len(line) > limit and current:
            parts.append(current.rstrip("\n"))
            current = ""
        while len(line) > limit:
            parts.append(line[:limit])
            line = line[limit:]
        current += line
    if current.strip():
        parts.append(current.rstrip("\n"))
    return parts


def send_message(token: str, chat_id: str, text: str, session=requests) -> None:
    for part in split_message(text):
        _call(token, "sendMessage", {"chat_id": chat_id, "text": part, "disable_web_page_preview": True}, session)


def send_file(token: str, chat_id: str, name: str, content: bytes, caption: str = "", session=requests) -> None:
    """Send a file. Telegram allows captions of up to 1024 characters."""
    payload = {"chat_id": chat_id, "caption": caption[:1024]}
    _call(token, "sendDocument", payload, session, files={"document": (name, content)})


@dataclass
class ChatInfo:
    chat_id: str
    name: str


def bot_username(token: str, session=requests) -> str:
    """The @username of the bot this token belongs to (fails clearly if the token is wrong)."""
    me = _call(token, "getMe", session=session)
    return me.get("username", "?")


def find_chat_id(token: str, session=requests) -> ChatInfo | None:
    """The chat of the most recent message sent to the bot (you must message it first)."""
    updates = _call(token, "getUpdates", {"timeout": 0}, session)
    for upd in reversed(updates):
        msg = upd.get("message") or upd.get("edited_message") or upd.get("channel_post") or upd.get("my_chat_member")
        if not msg or "chat" not in msg:
            continue
        chat = msg["chat"]
        name = chat.get("title") or " ".join(x for x in (chat.get("first_name"), chat.get("last_name")) if x)
        return ChatInfo(str(chat["id"]), name or chat.get("username", "?"))
    return None


TOKEN_PATTERN = re.compile(r"^\d{5,}:[A-Za-z0-9_-]{30,}$")
CHAT_ID_PATTERN = re.compile(r"^-?\d+$")


def token_problems(token: str | None) -> list[str]:
    """What looks wrong with a bot token, described WITHOUT revealing it."""
    if not token:
        return ["TELEGRAM_BOT_TOKEN is empty"]
    if TOKEN_PATTERN.match(token):
        return []
    problems = []
    if token != token.strip():
        problems.append("it has spaces before or after it")
    if token.strip()[:1] in "\"'" or token.strip()[-1:] in "\"'":
        problems.append("it has quote marks around it - remove them")
    if token.lower().startswith("bot"):
        problems.append("it starts with 'bot' - remove that, start from the numbers")
    if " " in token.strip():
        problems.append("it has a space in the middle")
    if ":" not in token:
        problems.append("it has no ':' - copy the WHOLE token (numbers, colon, letters)")
    if any(w in token.lower() for w in ("paste", "your", "token")):
        problems.append("it still looks like the placeholder text, not the real token")
    if not problems:
        problems.append(f"it doesn't look like a BotFather token ({len(token)} characters; expected like 123456789:AAE...)")
    return problems


def save_env_value(env_path: Path, key: str, value: str) -> None:
    """Set KEY=value in .env, replacing an existing line or adding one. Other lines are kept."""
    env_path = Path(env_path)
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    pattern = re.compile(rf"^\s*{re.escape(key)}\s*=")
    for i, line in enumerate(lines):
        if pattern.match(line):
            lines[i] = f"{key}={value}"
            break
    else:
        lines.append(f"{key}={value}")
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
