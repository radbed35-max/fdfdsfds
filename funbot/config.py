"""Настройки из переменных окружения. Секретов в коде нет."""
import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Config:
    bot_token: str
    admin_ids: frozenset[int]
    data_dir: Path
    encryption_key: str | None = None
    check_interval: int = 300
    request_pause: float = 3.0

    @classmethod
    def from_env(cls, env=None) -> "Config":
        env = os.environ if env is None else env
        missing = [name for name in ("BOT_TOKEN", "ADMIN_ID") if not env.get(name, "").strip()]
        if missing:
            raise SystemExit("Не заданы переменные окружения: " + ", ".join(missing))
        try:
            admins = frozenset(int(x) for x in env["ADMIN_ID"].split(",") if x.strip())
            interval = max(60, int(env.get("CHECK_INTERVAL", "300")))
        except ValueError:
            raise SystemExit("ADMIN_ID и CHECK_INTERVAL должны быть числами") from None
        if not admins or any(a <= 0 for a in admins):
            raise SystemExit("ADMIN_ID должен быть положительным числом")
        return cls(
            bot_token=env["BOT_TOKEN"].strip(),
            admin_ids=admins,
            data_dir=Path(env.get("DATA_DIR") or env.get("RAILWAY_VOLUME_MOUNT_PATH") or "."),
            encryption_key=env.get("ENCRYPTION_KEY") or None,
            check_interval=interval,
        )
