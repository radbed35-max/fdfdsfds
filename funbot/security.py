"""Доступ, шифрование golden_key, чистка логов."""
import base64
import hashlib
import logging
import os
import re
from pathlib import Path

from aiogram import BaseMiddleware
from cryptography.fernet import Fernet, InvalidToken

logger = logging.getLogger(__name__)

GOLDEN_KEY_RE = re.compile(r"[A-Za-z0-9]{32}")
BOT_TOKEN_RE = re.compile(r"\d{6,}:[A-Za-z0-9_-]{30,}")
COOKIE_RE = re.compile(r"(golden_key=|PHPSESSID=)[^;\s'\"]+")


def is_valid_golden_key(value: str) -> bool:
    """golden_key FunPay: 32 латинские буквы/цифры. Всё остальное не уйдёт в cookie."""
    return bool(GOLDEN_KEY_RE.fullmatch(value or ""))


class KeyVault:
    """Шифрует golden_key перед записью в базу."""

    def __init__(self, data_dir: Path, secret: str | None = None):
        if secret:
            key = base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest())
        else:
            path = Path(data_dir) / "secret.key"
            if not path.exists():
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as fh:
                    fh.write(Fernet.generate_key())
            key = path.read_bytes()
        self._fernet = Fernet(key)

    def encrypt(self, value: str) -> str:
        return self._fernet.encrypt(value.encode()).decode()

    def decrypt(self, value: str) -> str | None:
        try:
            return self._fernet.decrypt(value.encode()).decode()
        except (InvalidToken, ValueError):
            return None


class RedactingFormatter(logging.Formatter):
    """Вырезает секреты из всего, что попадает в лог, включая traceback."""

    secrets: set[str] = set()

    def format(self, record):
        text = super().format(record)
        for secret in self.secrets:
            text = text.replace(secret, "***")
        text = BOT_TOKEN_RE.sub("***", text)
        return COOKIE_RE.sub(r"\1***", text)


def setup_logging(*secrets: str) -> None:
    RedactingFormatter.secrets.update(s for s in secrets if s)
    handler = logging.StreamHandler()
    handler.setFormatter(RedactingFormatter("%(asctime)s | %(levelname)s | %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)


class AccessMiddleware(BaseMiddleware):
    """Пропускает только владельца и только в личном чате. Остальные не получают ответа."""

    def __init__(self, admin_ids: frozenset[int]):
        self.admin_ids = admin_ids

    async def __call__(self, handler, event, data):
        user = data.get("event_from_user")
        chat = data.get("event_chat")
        if user is None or user.id not in self.admin_ids or chat is None or chat.type != "private":
            logger.warning("Отклонён запрос от user_id=%s", getattr(user, "id", None))
            return None
        return await handler(event, data)
