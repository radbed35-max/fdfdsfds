"""Обработчики Telegram. Доступ проверяется раньше, в AccessMiddleware."""
import logging
import re
from pathlib import Path

import requests
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, FSInputFile, InputMediaPhoto, Message
from FunPayAPI import exceptions

from . import ui
from .funpay import NotConnected
from .security import is_valid_golden_key

logger = logging.getLogger(__name__)
ASSETS = Path(__file__).resolve().parent.parent / "assets"


class Input(StatesGroup):
    golden_key = State()
    search = State()


NUM = r"(\d{1,10})"
SUB = r"(-?\d{1,10})"
MODE = r"(all|on|off|find)"
GROUP_CB = re.compile(rf"^(tg|card|tc|now):{NUM}:{SUB}:{MODE}:{NUM}$")
LIST_CB = re.compile(rf"^(lots|refresh):{MODE}:{NUM}$")
BULK_CB = re.compile(rf"^bulk:(on|off|off!):{MODE}$")


class Panel:
    """Всё управление живёт в одном сообщении: меняются картинка, текст и кнопки."""

    def __init__(self, app):
        self.app = app
        self.file_ids: dict[str, str] = {}

    def photo(self, name):
        return self.file_ids.get(name) or FSInputFile(ASSETS / f"{name}.png")

    def _remember(self, name, message):
        if getattr(message, "photo", None):
            self.file_ids[name] = message.photo[-1].file_id

    async def send(self, bot: Bot, chat_id: int, screen: ui.Screen):
        message = await bot.send_photo(chat_id, self.photo(screen.image), caption=screen.text,
                                       reply_markup=screen.keyboard, parse_mode="HTML")
        self._remember(screen.image, message)

    async def show(self, callback: CallbackQuery, screen: ui.Screen):
        if not isinstance(callback.message, Message):
            # Telegram не даёт редактировать очень старые сообщения
            return await self.send(callback.bot, callback.from_user.id, screen)
        media = InputMediaPhoto(media=self.photo(screen.image), caption=screen.text, parse_mode="HTML")
        try:
            result = await callback.message.edit_media(media, reply_markup=screen.keyboard)
            self._remember(screen.image, result)
        except TelegramBadRequest as error:
            if "not modified" not in str(error):
                # старое сообщение без картинки или уже недоступно
                await self.send(callback.bot, callback.from_user.id, screen)

    # ---- экраны ----

    def home(self, notice=""):
        app = self.app
        account = app.gateway.account
        return ui.home(account=account.username if account else None, enabled=app.bumper.enabled,
                       paused_until=app.bumper.paused_until, selected=len(app.storage.selected()),
                       notice=notice)

    def settings(self):
        account = self.app.gateway.account
        notify = self.app.storage.get("notify", "all")
        return ui.settings(account=account.username if account else None,
                           notify=notify if notify in ui.NOTIFY_LABELS else "all")

    async def lots(self, mode="all", page=0, query="", force=False):
        groups = await self.app.gateway.groups(force=force)
        timers = {g.category_id: self.app.storage.timer(g.category_id) for g in groups}
        return ui.lots(groups, self.app.storage.selected(), timers, mode, page, query)


def build_router(app) -> Router:
    router = Router()
    panel = app.panel
    storage, gateway, bumper = app.storage, app.gateway, app.bumper

    async def query_of(state):
        return (await state.get_data()).get("query", "")

    async def lots_error(error) -> str:
        if isinstance(error, NotConnected):
            return "Сначала подключи FunPay в настройках"
        if isinstance(error, exceptions.UnauthorizedError):
            return "FunPay не принял golden_key. Введи новый в настройках"
        if isinstance(error, (requests.RequestException, exceptions.RequestFailedError)):
            logger.warning("FunPay не ответил: %s", type(error).__name__)
            return "FunPay не отвечает, попробуй позже"
        logger.error("Сбой обработки нажатия", exc_info=error)
        return "Что-то пошло не так, смотри лог бота"

    # ---- команды: регистрируются первыми, чтобы /cancel не стал «ключом» ----

    @router.message(CommandStart())
    async def start(message: Message, state: FSMContext):
        await state.clear()
        await panel.send(message.bot, message.chat.id, panel.home())

    @router.message(Command("cancel"))
    async def cancel(message: Message, state: FSMContext):
        await state.set_state(None)
        await panel.send(message.bot, message.chat.id, panel.home("Отменено"))

    @router.message(Command("lots"))
    async def lots_command(message: Message, state: FSMContext):
        await state.set_state(None)
        try:
            screen = await panel.lots()
        except Exception as error:
            screen = panel.home(await lots_error(error))
        await panel.send(message.bot, message.chat.id, screen)

    # ---- ввод ----

    async def delete_secret(message: Message):
        try:
            await message.delete()
        except TelegramBadRequest:
            await message.answer("⚠️ Не смог удалить сообщение с ключом. Удали его вручную.")

    async def accept_key(message: Message, state: FSMContext):
        token = (message.text or "").strip()
        await delete_secret(message)
        if not is_valid_golden_key(token):
            await panel.send(message.bot, message.chat.id, ui.prompt(
                "error", "❌ Это не похоже на golden_key: нужны 32 латинские буквы и цифры. "
                         "Отправь ещё раз.", "settings"))
            return
        app.redact(token)
        try:
            username = await gateway.connect(token)
        except Exception as error:
            logger.warning("Подключение к FunPay не удалось: %s", type(error).__name__)
            await panel.send(message.bot, message.chat.id, ui.prompt(
                "error", "❌ Не удалось подключиться. Проверь golden_key и отправь снова.",
                "settings"))
            return
        app.save_key(token)
        app.account_changed()
        await state.set_state(None)
        await panel.send(message.bot, message.chat.id, panel.home(f"✅ Подключён аккаунт {username}"))

    @router.message(Input.golden_key)
    async def key_input(message: Message, state: FSMContext):
        await accept_key(message, state)

    @router.message(Input.search, F.text)
    async def search_input(message: Message, state: FSMContext):
        query = " ".join(message.text.split())[:40]
        if is_valid_golden_key(query):
            await delete_secret(message)
            return
        await state.set_state(None)
        await state.update_data(query=query)
        try:
            screen = await panel.lots("find", 0, query)
        except Exception as error:
            screen = panel.home(await lots_error(error))
        await panel.send(message.bot, message.chat.id, screen)

    @router.message()
    async def other(message: Message):
        if is_valid_golden_key((message.text or "").strip()):
            await delete_secret(message)
            await panel.send(message.bot, message.chat.id, panel.home(
                "Похоже на golden_key, я удалил сообщение. Ввод ключа: Настройки"))
        else:
            await panel.send(message.bot, message.chat.id, panel.home())

    # ---- кнопки ----

    @router.callback_query()
    async def buttons(callback: CallbackQuery, state: FSMContext):
        data = callback.data or ""
        if callback.message is None:
            return await callback.answer()
        await state.set_state(None)
        notice, alert, screen = None, False, None
        try:
            if data == "noop":
                pass
            elif data == "home":
                screen = panel.home()
            elif data == "help":
                screen = ui.help_screen()
            elif data == "stats":
                screen = ui.stats(storage.history(), storage.stats_since(storage.clock() - 86400))
            elif data == "settings":
                screen = panel.settings()
            elif data.startswith("notify:") and data[7:] in ui.NOTIFY_LABELS:
                storage.set("notify", data[7:])
                screen = panel.settings()
            elif data == "key":
                await state.set_state(Input.golden_key)
                screen = ui.prompt("settings", "🔑 Отправь golden_key одним сообщением. "
                                               "Я сразу удалю его из чата.", "settings")
            elif data == "check":
                groups = await gateway.groups(force=True)
                notice = (f"✅ Подключение работает. Групп: {len(groups)}, "
                          f"лотов: {sum(len(g.lots) for g in groups)}")
                alert = True
            elif data == "forget":
                screen = ui.confirm("🗑 Удалить golden_key и остановить поднятие?",
                                    "forget!", "settings")
            elif data == "forget!":
                app.forget_key()
                screen = panel.settings()
            elif data == "start":
                if not gateway.connected:
                    notice, alert = "Сначала подключи FunPay", True
                elif not storage.selected():
                    notice, alert = "Сначала включи хотя бы одну группу в «Мои лоты»", True
                else:
                    bumper.start()
                    notice, screen = "Автоподнятие запущено", panel.home()
            elif data == "stop":
                bumper.stop()
                notice, screen = "Остановлено", panel.home()
            elif data in ("pause:1", "pause:3", "pause:8"):
                if bumper.enabled:
                    bumper.snooze(int(data[6:]))
                screen = panel.home()
            elif data == "search":
                await state.set_state(Input.search)
                screen = ui.prompt("lots", "🔎 Что искать? Отправь игру, раздел или часть названия.",
                                   "lots:all:0")
            elif match := LIST_CB.match(data):
                action, mode, page = match.groups()
                screen = await panel.lots(mode, int(page), await query_of(state),
                                          force=action == "refresh")
                if action == "refresh":
                    notice = "Список обновлён"
            elif match := BULK_CB.match(data):
                action, mode = match.groups()
                if action == "off":
                    screen = ui.confirm("✖️ Выключить все группы в этом списке?",
                                        f"bulk:off!:{mode}", f"lots:{mode}:0")
                else:
                    query = await query_of(state)
                    groups = ui.filter_groups(await gateway.groups(), storage.selected(), mode, query)
                    storage.select([g.key for g in groups if g.raisable], action == "on")
                    screen = await panel.lots(mode, 0, query)
            elif match := GROUP_CB.match(data):
                screen, notice, alert = await group_action(match, state)
            else:
                notice = "Кнопка устарела, нажми /start"
        except Exception as error:
            notice, alert = await lots_error(error), True
        # отвечаем до перерисовки, чтобы Telegram не счёл нажатие просроченным
        await callback.answer(notice, show_alert=alert)
        if screen:
            await panel.show(callback, screen)

    async def group_action(match, state):
        action, cat, sub, mode, page = match.groups()
        key, page = (int(cat), int(sub)), int(page)
        groups = await gateway.groups()
        group = next((g for g in groups if g.key == key), None)
        if group is None:
            return await panel.lots(mode, page, await query_of(state)), "Этой группы больше нет", False
        notice, alert = None, False
        if action in ("tg", "tc", "now") and not group.raisable:
            notice, alert = "Валютные предложения не поднимаются", True
        elif action in ("tg", "tc"):
            enabled = key not in storage.selected()
            storage.select([key], enabled)
            notice = "Включено" if enabled else "Выключено"
        elif action == "now":
            subs = {g.subcategory_id for g in groups
                    if g.category_id == group.category_id and g.raisable
                    and (g.key in storage.selected() or g.key == key)}
            result = await bumper.raise_category(group.category_id, group.game, sorted(subs),
                                                 force=True)
            alert = True
            notice = {"ok": "✅ Лоты подняты",
                      "wait": f"⏳ FunPay просит подождать {ui.duration(result.wait)}"}.get(
                          result.status, f"⚠️ {result.message}"[:190])
        if action == "tg":
            return await panel.lots(mode, page, await query_of(state)), notice, alert
        return ui.card(group, storage.selected(), storage.timer(group.category_id),
                       mode, page), notice, alert

    return router
