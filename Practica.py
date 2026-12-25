
import asyncio
import logging
import sqlite3
import time
import html
from datetime import timedelta

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)

from FunPayAPI import Account, exceptions


# ============================================================
#                    1. ОСНОВНЫЕ НАСТРОЙКИ
# ============================================================

BOT_TOKEN = "9097036729:AAHfhF8UxloXA39tU1HT7wNHb1H0lmcu3jE"

ADMIN_ID = 6620385107

DATABASE = "funpay_bot.db"

CHECK_INTERVAL = 300

PAGE_SIZE = 12

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

logger = logging.getLogger(__name__)


# ============================================================
#                    2. БАЗА ДАННЫХ
# ============================================================

db = sqlite3.connect(
    DATABASE,
    check_same_thread=False
)

db.execute("""
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
)
""")

db.execute("""
CREATE TABLE IF NOT EXISTS selected_categories (
    category_id INTEGER,
    subcategory_id INTEGER,
    PRIMARY KEY(category_id, subcategory_id)
)
""")

db.execute("""
CREATE TABLE IF NOT EXISTS category_timers (
    category_id INTEGER,
    subcategory_id INTEGER,
    cooldown_until REAL DEFAULT 0,
    next_check_at REAL DEFAULT 0,
    PRIMARY KEY(category_id, subcategory_id)
)
""")

db.commit()


def get_setting(key, default=None):
    row = db.execute(
        "SELECT value FROM settings WHERE key=?",
        (key,)
    ).fetchone()

    return row[0] if row else default


def set_setting(key, value):
    db.execute(
        "INSERT OR REPLACE INTO settings VALUES (?, ?)",
        (key, str(value))
    )
    db.commit()


def get_selected():
    return set(
        db.execute(
            "SELECT category_id, subcategory_id "
            "FROM selected_categories"
        ).fetchall()
    )


def is_selected(category_id, subcategory_id):
    return (category_id, subcategory_id) in get_selected()


def change_selection(category_id, subcategory_id, enabled):
    if enabled:
        db.execute(
            """
            INSERT OR IGNORE INTO selected_categories
            VALUES (?, ?)
            """,
            (category_id, subcategory_id)
        )
    else:
        db.execute(
            """
            DELETE FROM selected_categories
            WHERE category_id=? AND subcategory_id=?
            """,
            (category_id, subcategory_id)
        )

    db.commit()


def get_timer(category_id, subcategory_id):
    row = db.execute(
        """
        SELECT cooldown_until, next_check_at
        FROM category_timers
        WHERE category_id=? AND subcategory_id=?
        """,
        (category_id, subcategory_id)
    ).fetchone()

    if not row:
        return 0, 0

    return row


def save_timer(category_id, subcategory_id, cooldown, next_check):
    db.execute(
        """
        INSERT OR REPLACE INTO category_timers
        VALUES (?, ?, ?, ?)
        """,
        (
            category_id,
            subcategory_id,
            cooldown,
            next_check
        )
    )

    db.commit()


# ============================================================
#                    3. СОСТОЯНИЯ БОТА
# ============================================================

class Settings(StatesGroup):
    waiting_for_key = State()


class Selection(StatesGroup):
    waiting_for_numbers = State()


# ============================================================
#                    4. TELEGRAM И FUNPAY
# ============================================================

bot = Bot(token=BOT_TOKEN)

dp = Dispatcher(storage=MemoryStorage())

account = None

account_lock = asyncio.Lock()

autobump_enabled = get_setting(
    "autobump_enabled",
    "0"
) == "1"


def is_admin(user_id):
    return user_id == ADMIN_ID


def connect_funpay(token):
    acc = Account(token).get()

    profile = acc.get_user(acc.id)

    return acc, profile


def get_products():
    if account is None:
        raise Exception("FunPay не подключён.")

    profile = account.get_user(account.id)

    return profile.get_lots()


# ============================================================
#                    5. ГРУППИРОВКА ТОВАРОВ
# ============================================================

def get_numbered_products():
    lots = get_products()

    grouped = {}

    for lot in lots:

        if not lot.subcategory:
            continue

        category_id = lot.subcategory.category.id

        subcategory_id = lot.subcategory.id

        key = (category_id, subcategory_id)

        if key not in grouped:

            grouped[key] = {
                "category_id": category_id,
                "subcategory_id": subcategory_id,
                "name": lot.subcategory.name,
                "lots": []
            }

        grouped[key]["lots"].append(lot)

    result = list(grouped.values())

    result.sort(
        key=lambda item: (
            item["category_id"],
            item["subcategory_id"]
        )
    )

    return result


# ============================================================
#                    6. ОТОБРАЖЕНИЕ COOLDOWN
# ============================================================

def format_time(seconds):

    seconds = max(0, int(seconds))

    hours = seconds // 3600

    minutes = (seconds % 3600) // 60

    if hours:
        return f"{hours} ч {minutes} мин"

    if minutes:
        return f"{minutes} мин"

    return "Меньше минуты"


def get_cooldown_text(category_id, subcategory_id):

    cooldown, next_check = get_timer(
        category_id,
        subcategory_id
    )

    now = time.time()

    if cooldown > now:
        return format_time(cooldown - now)

    if next_check > now:
        return "Проверка через " + format_time(
            next_check - now
        )

    return "Проверка доступна"


# ============================================================
#                    7. СОЗДАНИЕ СПИСКА ТОВАРОВ
# ============================================================

def build_products_text(page=0):

    products = get_numbered_products()

    selected = get_selected()

    total = len(products)

    if total == 0:
        return "📦 Твои товары не найдены."

    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)

    page = max(0, min(page, pages - 1))

    start = page * PAGE_SIZE

    end = min(start + PAGE_SIZE, total)

    lines = [
        "🚀 <b>АВТОПОДНЯТИЕ</b>",
        "",
        f"📦 Всего групп товаров: {total}",
        f"🟢 Добавлено: {len(selected)}",
        "",
        "━━━━━━━━━━━━━━━━━━"
    ]

    now = time.time()

    for index in range(start, end):

        item = products[index]

        category_id = item["category_id"]

        subcategory_id = item["subcategory_id"]

        key = (category_id, subcategory_id)

        status = (
            "🟢 Добавлено"
            if key in selected
            else "⚪ Убрано"
        )

        cooldown = get_cooldown_text(
            category_id,
            subcategory_id
        )

        lines.append(
            f"\n<b>{index + 1}. "
            f"{html.escape(item['name'])}</b>"
        )

        lines.append(f"⏱ КД: {cooldown}")

        lines.append(f"Статус: {status}")

        lines.append(
            f"Товаров в группе: {len(item['lots'])}"
        )

        for lot in item["lots"][:3]:

            name = html.escape(
                lot.description or "Без названия"
            )

            lines.append(f"   • {name}")

        if len(item["lots"]) > 3:

            lines.append(
                f"   • И ещё {len(item['lots']) - 3} товаров"
            )

        lines.append("━━━━━━━━━━━━━━━━━━")

    lines.append("")

    lines.append(
        f"Страница {page + 1} из {pages}"
    )

    lines.append(
        "\nВыбери действие ниже."
    )

    return "\n".join(lines)


# ============================================================
#                    8. КЛАВИАТУРЫ
# ============================================================

def main_keyboard():

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🚀 Автоподнятие",
                    callback_data="autobump"
                )
            ],
            [
                InlineKeyboardButton(
                    text="⚙️ Настройки",
                    callback_data="settings"
                )
            ]
        ]
    )


def settings_keyboard():

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🔑 Изменить golden_key",
                    callback_data="set_key"
                )
            ],
            [
                InlineKeyboardButton(
                    text="🔍 Проверить подключение",
                    callback_data="check_connection"
                )
            ],
            [
                InlineKeyboardButton(
                    text="⬅️ Назад",
                    callback_data="home"
                )
            ]
        ]
    )


def products_keyboard(page=0):

    products = get_numbered_products()

    pages = max(
        1,
        (len(products) + PAGE_SIZE - 1) // PAGE_SIZE
    )

    buttons = []

    buttons.append([
        InlineKeyboardButton(
            text="➕ Добавить",
            callback_data="select_add"
        ),
        InlineKeyboardButton(
            text="➖ Убрать",
            callback_data="select_remove"
        )
    ])

    navigation = []

    if page > 0:
        navigation.append(
            InlineKeyboardButton(
                text="⬅️",
                callback_data=f"products_page:{page - 1}"
            )
        )

    if page < pages - 1:
        navigation.append(
            InlineKeyboardButton(
                text="➡️",
                callback_data=f"products_page:{page + 1}"
            )
        )

    if navigation:
        buttons.append(navigation)

    buttons.append([
        InlineKeyboardButton(
            text="🔄 Обновить",
            callback_data=f"products_page:{page}"
        )
    ])

    buttons.append([
        InlineKeyboardButton(
            text="▶️ Запустить автоподнятие",
            callback_data="bump_start"
        )
    ])

    buttons.append([
        InlineKeyboardButton(
            text="⏸ Остановить",
            callback_data="bump_stop"
        )
    ])

    buttons.append([
        InlineKeyboardButton(
            text="⬅️ Главное меню",
            callback_data="home"
        )
    ])

    return InlineKeyboardMarkup(
        inline_keyboard=buttons
    )


# ============================================================
#                    9. ГЛАВНОЕ МЕНЮ
# ============================================================

@dp.message(CommandStart())
async def start(message: Message):

    if not is_admin(message.from_user.id):

        return await message.answer(
            "⛔ Доступ запрещён."
        )

    await message.answer(
        "👋 <b>FUNPAY AUTO BUMP</b>\n\n"
        "Панель управления ботом.",
        reply_markup=main_keyboard(),
        parse_mode="HTML"
    )


@dp.callback_query(F.data == "home")
async def home(callback: CallbackQuery):

    if not is_admin(callback.from_user.id):

        return await callback.answer(
            "Нет доступа",
            show_alert=True
        )

    await callback.message.edit_text(
        "🏠 <b>Главное меню</b>",
        reply_markup=main_keyboard(),
        parse_mode="HTML"
    )

    await callback.answer()


# ============================================================
#                    10. НАСТРОЙКИ
# ============================================================

@dp.callback_query(F.data == "settings")
async def settings_menu(callback: CallbackQuery):

    if not is_admin(callback.from_user.id):
        return await callback.answer("Нет доступа", show_alert=True)

    status = (
        "🟢 Подключён"
        if account
        else "🔴 Не подключён"
    )

    await callback.message.edit_text(
        "⚙️ <b>НАСТРОЙКИ</b>\n\n"
        f"FunPay: {status}",
        reply_markup=settings_keyboard(),
        parse_mode="HTML"
    )

    await callback.answer()


@dp.callback_query(F.data == "set_key")
async def set_key(callback: CallbackQuery, state: FSMContext):

    if not is_admin(callback.from_user.id):
        return await callback.answer("Нет доступа", show_alert=True)

    await state.set_state(Settings.waiting_for_key)

    await callback.message.answer(
        "🔑 Отправь свой golden_key.\n\n"
        "Сообщение с ключом будет удалено после получения."
    )

    await callback.answer()


@dp.message(Settings.waiting_for_key)
async def receive_key(message: Message, state: FSMContext):

    global account

    if not is_admin(message.from_user.id):
        return

    token = (message.text or "").strip()

    await message.delete()

    if not token:
        await message.answer("❌ Ключ пустой.")
        return

    status_message = await message.answer(
        "⏳ Проверяю подключение к FunPay..."
    )

    try:

        async with account_lock:

            new_account, _ = await asyncio.to_thread(
                connect_funpay,
                token
            )

            account = new_account

            set_setting("golden_key", token)

        await status_message.edit_text(
            "✅ <b>FunPay успешно подключён!</b>\n\n"
            f"Аккаунт: {html.escape(account.username)}",
            parse_mode="HTML"
        )

    except Exception:

        logger.exception("FunPay connection error")

        await status_message.edit_text(
            "❌ Не удалось подключиться.\n"
            "Проверь golden_key и попробуй снова."
        )

    await state.clear()


@dp.callback_query(F.data == "check_connection")
async def check_connection(callback: CallbackQuery):

    if not is_admin(callback.from_user.id):
        return await callback.answer("Нет доступа", show_alert=True)

    if not account:
        return await callback.answer(
            "Сначала подключи FunPay",
            show_alert=True
        )

    try:

        async with account_lock:

            profile = await asyncio.to_thread(
                account.get_user,
                account.id
            )

        await callback.message.answer(
            f"✅ Подключение работает!\n"
            f"Аккаунт: {profile.username}\n"
            f"Товаров: {len(profile.get_lots())}"
        )

    except Exception as error:

        await callback.message.answer(
            f"❌ Ошибка: {str(error)[:200]}"
        )

    await callback.answer()


# ============================================================
#                    11. ОТОБРАЖЕНИЕ ТОВАРОВ
# ============================================================

async def show_products(message, page=0):

    if not account:

        await message.answer(
            "❌ Сначала подключи FunPay в настройках."
        )

        return

    try:

        async with account_lock:

            text = await asyncio.to_thread(
                build_products_text,
                page
            )

            keyboard = await asyncio.to_thread(
                products_keyboard,
                page
            )

        await message.answer(
            text,
            reply_markup=keyboard,
            parse_mode="HTML"
        )

    except Exception:

        logger.exception("Products loading error")

        await message.answer(
            "❌ Не удалось загрузить товары."
        )


@dp.callback_query(F.data == "autobump")
async def autobump_menu(callback: CallbackQuery):

    if not is_admin(callback.from_user.id):
        return await callback.answer("Нет доступа", show_alert=True)

    await callback.answer()

    await show_products(callback.message)


@dp.callback_query(F.data.startswith("products_page:"))
async def products_page(callback: CallbackQuery):

    if not is_admin(callback.from_user.id):
        return await callback.answer("Нет доступа", show_alert=True)

    page = int(callback.data.split(":")[1])

    try:

        async with account_lock:

            text = await asyncio.to_thread(
                build_products_text,
                page
            )

            keyboard = await asyncio.to_thread(
                products_keyboard,
                page
            )

        await callback.message.edit_text(
            text,
            reply_markup=keyboard,
            parse_mode="HTML"
        )

    except Exception:

        logger.exception("Products page error")

        await callback.answer(
            "Ошибка обновления списка",
            show_alert=True
        )

        return

    await callback.answer()


# ============================================================
#                    12. ДОБАВЛЕНИЕ И УДАЛЕНИЕ
# ============================================================

@dp.callback_query(F.data.in_({
    "select_add",
    "select_remove"
}))
async def select_action(
    callback: CallbackQuery,
    state: FSMContext
):

    if not is_admin(callback.from_user.id):
        return await callback.answer("Нет доступа", show_alert=True)

    action = (
        "add"
        if callback.data == "select_add"
        else "remove"
    )

    await state.set_state(
        Selection.waiting_for_numbers
    )

    await state.update_data(
        action=action,
        message_id=callback.message.message_id,
        chat_id=callback.message.chat.id
    )

    if action == "add":

        text = (
            "➕ <b>ДОБАВЛЕНИЕ</b>\n\n"
            "Отправь номера товаров через запятую.\n\n"
            "Пример:\n"
            "<code>1, 3, 5</code>\n\n"
            "Чтобы отменить, отправь /cancel."
        )

    else:

        text = (
            "➖ <b>УДАЛЕНИЕ</b>\n\n"
            "Отправь номера товаров через запятую.\n\n"
            "Пример:\n"
            "<code>1, 3, 5</code>\n\n"
            "Чтобы отменить, отправь /cancel."
        )

    await callback.message.edit_text(
        text,
        parse_mode="HTML"
    )

    await callback.answer()


@dp.message(F.text == "/cancel")
async def cancel_selection(
    message: Message,
    state: FSMContext
):

    if not is_admin(message.from_user.id):
        return

    data = await state.get_data()

    if not data.get("action"):
        return

    await state.clear()

    await show_products(message)


@dp.message(Selection.waiting_for_numbers)
async def process_selection(
    message: Message,
    state: FSMContext
):

    if not is_admin(message.from_user.id):
        return

    data = await state.get_data()

    action = data.get("action")

    try:

        numbers = [
            int(value.strip())
            for value in message.text.split(",")
        ]

        if not numbers or any(number <= 0 for number in numbers):
            raise ValueError

        numbers = list(dict.fromkeys(numbers))

    except (ValueError, AttributeError):

        await message.answer(
            "❌ Неверный формат.\n"
            "Пример: 1, 3, 5"
        )

        return

    try:

        async with account_lock:

            products = await asyncio.to_thread(
                get_numbered_products
            )

        invalid = [
            number
            for number in numbers
            if number > len(products)
        ]

        if invalid:

            await message.answer(
                "❌ Неверные номера: "
                + ", ".join(map(str, invalid))
            )

            return

        for number in numbers:

            item = products[number - 1]

            change_selection(
                item["category_id"],
                item["subcategory_id"],
                action == "add"
            )

        chat_id = data["chat_id"]

        message_id = data["message_id"]

        await state.clear()

        page = 0

        text = await asyncio.to_thread(
            build_products_text,
            page
        )

        keyboard = await asyncio.to_thread(
            products_keyboard,
            page
        )

        await bot.edit_message_text(
            chat_id=chat_id,
            message_id=message_id,
            text=text,
            reply_markup=keyboard,
            parse_mode="HTML"
        )

        result = (
            "🟢 Добавлено"
            if action == "add"
            else "⚪ Убрано"
        )

        await message.answer(
            f"✅ {result}.\n"
            f"Обработано групп: {len(numbers)}."
        )

    except Exception:

        logger.exception("Selection error")

        await message.answer(
            "❌ Ошибка изменения списка."
        )


# ============================================================
#                    13. ЗАПУСК АВТОПОДНЯТИЯ
# ============================================================

@dp.callback_query(F.data == "bump_start")
async def bump_start(callback: CallbackQuery):

    global autobump_enabled

    if not is_admin(callback.from_user.id):
        return await callback.answer("Нет доступа", show_alert=True)

    if not account:
        return await callback.answer(
            "Сначала подключи FunPay",
            show_alert=True
        )

    if not get_selected():
        return await callback.answer(
            "Сначала добавь товары",
            show_alert=True
        )

    autobump_enabled = True

    set_setting("autobump_enabled", "1")

    await callback.answer(
        "Автоподнятие запущено!",
        show_alert=True
    )


@dp.callback_query(F.data == "bump_stop")
async def bump_stop(callback: CallbackQuery):

    global autobump_enabled

    if not is_admin(callback.from_user.id):
        return await callback.answer("Нет доступа", show_alert=True)

    autobump_enabled = False

    set_setting("autobump_enabled", "0")

    await callback.answer(
        "Автоподнятие остановлено!",
        show_alert=True
    )


# ============================================================
#                    14. ОБРАБОТКА COOLDOWN
# ============================================================

def convert_wait_time(value):

    if isinstance(value, timedelta):
        return max(0, int(value.total_seconds()))

    if isinstance(value, (int, float)):
        return max(0, int(value))

    return None


def raise_category(category_id, subcategory_id):

    return account.raise_lots(
        category_id=category_id,
        subcategories=[subcategory_id]
    )


# ============================================================
#                    15. ФОНОВЫЙ WORKER
# ============================================================

async def autobump_worker():

    while True:

        try:

            if not autobump_enabled or account is None:

                await asyncio.sleep(5)

                continue

            selected = list(get_selected())

            now = time.time()

            for category_id, subcategory_id in selected:

                if not autobump_enabled:
                    break

                cooldown, next_check = get_timer(
                    category_id,
                    subcategory_id
                )

                if now < cooldown:
                    continue

                if now < next_check:
                    continue

                try:

                    async with account_lock:

                        result = await asyncio.to_thread(
                            raise_category,
                            category_id,
                            subcategory_id
                        )

                    if result:

                        save_timer(
                            category_id,
                            subcategory_id,
                            0,
                            time.time() + CHECK_INTERVAL
                        )

                        await bot.send_message(
                            ADMIN_ID,
                            "✅ <b>Предложения подняты!</b>\n\n"
                            f"Категория: {category_id}\n"
                            f"Подкатегория: {subcategory_id}",
                            parse_mode="HTML"
                        )

                except exceptions.RaiseError as error:

                    delay = convert_wait_time(
                        getattr(error, "wait_time", None)
                    )

                    if delay is None:

                        delay = CHECK_INTERVAL

                    cooldown_until = time.time() + delay

                    save_timer(
                        category_id,
                        subcategory_id,
                        cooldown_until,
                        cooldown_until + 5
                    )

                    logger.info(
                        "Cooldown %s/%s: %s seconds",
                        category_id,
                        subcategory_id,
                        delay
                    )

                except Exception:

                    logger.exception(
                        "Raise error: %s/%s",
                        category_id,
                        subcategory_id
                    )

                    save_timer(
                        category_id,
                        subcategory_id,
                        0,
                        time.time() + CHECK_INTERVAL
                    )

                await asyncio.sleep(3)

        except Exception:

            logger.exception("Worker error")

        await asyncio.sleep(5)


# ============================================================
#                    16. ЗАПУСК БОТА
# ============================================================

async def main():

    global account

    if BOT_TOKEN == "ВСТАВЬ_СЮДА_ТОКЕН_TELEGRAM":

        raise RuntimeError(
            "Сначала укажи BOT_TOKEN в начале файла!"
        )

    saved_key = get_setting("golden_key")

    if saved_key:

        try:

            async with account_lock:

                account, _ = await asyncio.to_thread(
                    connect_funpay,
                    saved_key
                )

            logger.info(
                "FunPay connected: %s",
                account.username
            )

        except Exception:

            account = None

            logger.exception(
                "Не удалось восстановить подключение FunPay"
            )

    asyncio.create_task(autobump_worker())

    logger.info("Telegram bot started")

    await dp.start_polling(bot)


if __name__ == "__main__":

    try:
        asyncio.run(main())

    except KeyboardInterrupt:
        logger.info("Bot stopped")