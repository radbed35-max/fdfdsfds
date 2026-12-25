"""Сборка и запуск бота."""
import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, ErrorEvent

from . import ui
from .bumper import Bumper
from .config import Config
from .funpay import FunPayGateway
from .handlers import Panel, build_router
from .security import AccessMiddleware, KeyVault, RedactingFormatter, setup_logging
from .storage import Storage

logger = logging.getLogger(__name__)


class App:
    def __init__(self, config: Config, session=None, gateway: FunPayGateway | None = None):
        self.config = config
        config.data_dir.mkdir(parents=True, exist_ok=True)
        self.storage = Storage(config.data_dir / "funpay_bot.db")
        self.vault = KeyVault(config.data_dir, config.encryption_key)
        self.gateway = gateway or FunPayGateway()
        self.bot = Bot(token=config.bot_token, session=session)
        self.bumper = Bumper(self.storage, self.gateway, self.notify,
                             config.check_interval, config.request_pause)
        self.panel = Panel(self)
        self.dp = Dispatcher(storage=MemoryStorage())
        self.dp.update.outer_middleware(AccessMiddleware(config.admin_ids))
        self.dp.include_router(build_router(self))
        self.dp.errors.register(self.on_error)

    async def on_error(self, event: ErrorEvent):
        logger.error("Ошибка обработчика", exc_info=event.exception)
        return True

    def redact(self, secret: str):
        RedactingFormatter.secrets.add(secret)

    def save_key(self, key: str):
        self.storage.set("golden_key_enc", self.vault.encrypt(key))
        self.storage.delete("golden_key")

    def load_key(self) -> str | None:
        plain = self.storage.get("golden_key")      # база от старой версии бота
        if plain:
            self.save_key(plain)
            self.storage.db.execute("VACUUM")       # стереть открытый ключ из файла
            return plain
        stored = self.storage.get("golden_key_enc")
        return self.vault.decrypt(stored) if stored else None

    def account_changed(self):
        """Кулдауны принадлежат аккаунту FunPay: у другого аккаунта свои."""
        account_id = str(self.gateway.account.id)
        if self.storage.get("account_id") not in (None, account_id):
            self.storage.clear_timers()
        self.storage.set("account_id", account_id)
        self.storage.delete("plan_error")
        self.storage.reset_checks()

    def forget_key(self):
        self.bumper.stop()
        self.gateway.disconnect()
        self.storage.delete("golden_key_enc")

    async def restore_connection(self):
        key = self.load_key()
        if not key:
            if self.storage.get("golden_key_enc"):
                logger.warning("Не могу расшифровать golden_key: сменился ENCRYPTION_KEY? "
                               "Введи ключ заново")
            return
        self.redact(key)
        try:
            logger.info("FunPay подключён: %s", await self.gateway.connect(key))
            self.account_changed()
        except Exception as error:
            logger.warning("Не удалось восстановить подключение: %s", type(error).__name__)

    async def notify(self, kind: str, text: str):
        title, image = (("✅ <b>Лоты подняты</b>", "success") if kind == "ok"
                        else ("⚠️ <b>Не удалось поднять</b>", "error"))
        screen = ui.Screen(image, f"{title}\n{ui.esc(text, 250)}", ui.kb([ui.BACK]))
        for admin_id in self.config.admin_ids:
            await self.panel.send(self.bot, admin_id, screen)

    async def keep_connected(self):
        """Если при старте FunPay не ответил, пробуем снова."""
        while True:
            await asyncio.sleep(60)
            if not self.gateway.connected and self.storage.get("golden_key_enc"):
                await self.restore_connection()

    async def run(self):
        await self.restore_connection()
        try:
            await self.bot.set_my_commands([
                BotCommand(command="start", description="🚀 Главное меню"),
                BotCommand(command="lots", description="📦 Мои лоты"),
                BotCommand(command="cancel", description="✖️ Отменить ввод")])
            await self.bot.set_my_description(
                "🚀 Личная панель автоподнятия лотов FunPay. Доступ только у владельца.")
        except Exception as error:
            logger.warning("Не удалось обновить описание бота: %s", type(error).__name__)
        tasks = [asyncio.create_task(self.bumper.run()),
                 asyncio.create_task(self.keep_connected())]
        try:
            await self.dp.start_polling(self.bot, allowed_updates=["message", "callback_query"])
        finally:
            for task in tasks:
                task.cancel()


def main():
    config = Config.from_env()
    setup_logging(config.bot_token, config.encryption_key or "")
    asyncio.run(App(config).run())
