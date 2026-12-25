"""Экраны бота: картинка + подпись + кнопки. Только отрисовка, без сети."""
import html
import time
from dataclasses import dataclass

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

PAGE_SIZE = 6
LOTS_PER_CARD = 8
FILTERS = {"all": "Все", "on": "Включённые", "off": "Выключенные", "find": "Поиск"}
NOTIFY_LABELS = {"all": "все", "errors": "только ошибки", "off": "выключены"}


@dataclass
class Screen:
    image: str
    text: str
    keyboard: InlineKeyboardMarkup


def esc(value, limit=60) -> str:
    """Обрезает ДО экранирования, чтобы не разорвать &amp; посередине."""
    value = " ".join(str(value).split())
    if len(value) > limit:
        value = value[:limit - 1] + "…"
    return html.escape(value)


def duration(seconds) -> str:
    seconds = max(0, int(seconds))
    hours, minutes = seconds // 3600, seconds % 3600 // 60
    if hours:
        return f"{hours} ч {minutes} мин"
    return f"{minutes} мин" if minutes else "меньше минуты"


def btn(text, data):
    return InlineKeyboardButton(text=text, callback_data=data)


def kb(*rows):
    return InlineKeyboardMarkup(inline_keyboard=[row for row in rows if row])


BACK = btn("⬅️ Главное меню", "home")


def timer_label(timer, now) -> str:
    if timer["cooldown_until"] > now:
        return "⏳ " + duration(timer["cooldown_until"] - now)
    if timer["last_error"]:
        return "⚠️ ошибка"
    if timer["next_check_at"] > now:
        return "🔁 " + duration(timer["next_check_at"] - now)
    return "🟢 готово"


def home(*, account, enabled, paused_until, selected, notice="") -> Screen:
    now = time.time()
    if not enabled:
        state = "⏹ остановлено"
    elif paused_until > now:
        state = "💤 пауза ещё " + duration(paused_until - now)
    else:
        state = "▶️ работает"
    text = ("🚀 <b>FunPay Auto Bump</b>\n\n"
            f"Аккаунт: {esc(account) if account else '🔴 не подключён'}\n"
            f"Автоподнятие: {state}\n"
            f"Выбрано групп: {selected}")
    if notice:
        text += "\n\n" + esc(notice, 200)
    run = [btn("⏹ Остановить", "stop")] if enabled else [btn("▶️ Запустить", "start")]
    pause = []
    if enabled:
        pause = ([btn("⏯ Снять паузу", "start")] if paused_until > now else
                 [btn(f"💤 {h} ч", f"pause:{h}") for h in (1, 3, 8)])
    return Screen("home", text, kb(
        [btn("📦 Мои лоты", "lots:all:0")], run, pause,
        [btn("📊 История", "stats"), btn("⚙️ Настройки", "settings")],
        [btn("❓ Что умеет бот", "help")]))


def filter_groups(groups, selected, mode, query=""):
    if mode == "on":
        return [g for g in groups if g.key in selected]
    if mode == "off":
        return [g for g in groups if g.key not in selected]
    if mode == "find":
        q = query.casefold()
        if not q:           # запрос забыт (перезапуск, /start): «все» выбирать нельзя
            return []
        return [g for g in groups if q in f"{g.game} {g.name}".casefold()
                or any(q in lot.title.casefold() for lot in g.lots)]
    return list(groups)


def lots(groups, selected, timers, mode="all", page=0, query="") -> Screen:
    shown = filter_groups(groups, selected, mode, query)
    pages = max(1, -(-len(shown) // PAGE_SIZE))
    page = max(0, min(page, pages - 1))
    now = time.time()
    on = sum(g.key in selected for g in groups)
    lines = [f"📦 <b>Мои лоты</b> · {FILTERS[mode]}",
             f"Групп: {len(groups)} · включено: {on} · лотов: {sum(len(g.lots) for g in groups)}"]
    if mode == "find":
        lines.append(f"Запрос: <code>{esc(query, 40)}</code> · найдено: {len(shown)}")
    lines.append("")
    rows = []
    for group in shown[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]:
        cat, sub = group.key
        if not group.raisable:
            mark, state = "🚫", "валюта, не поднимается"
        else:
            mark = "✅" if group.key in selected else "⬜"
            state = timer_label(timers[cat], now)
        lines.append(f"{mark} <b>{esc(group.game, 28)}</b> · {esc(group.name, 28)}\n"
                     f"      {len(group.lots)} шт. · {state}")
        label = " ".join(f"{group.game} · {group.name}".split())[:30]
        rows.append([btn(f"{mark} {label}", f"tg:{cat}:{sub}:{mode}:{page}"),
                     btn("ℹ️", f"card:{cat}:{sub}:{mode}:{page}")])
    if not shown:
        lines.append("Здесь пусто.")
    nav = []
    if pages > 1:
        nav = [btn("◀️", f"lots:{mode}:{(page - 1) % pages}"),
               btn(f"{page + 1}/{pages}", "noop"),
               btn("▶️", f"lots:{mode}:{(page + 1) % pages}")]
    tabs = [btn(("• " if key == mode else "") + FILTERS[key], f"lots:{key}:0")
            for key in ("all", "on", "off")]
    return Screen("lots", "\n".join(lines), kb(
        *rows, nav, tabs,
        [btn("☑️ Включить все", f"bulk:on:{mode}"), btn("✖️ Выключить все", f"bulk:off:{mode}")],
        [btn("🔎 Поиск", "search"), btn("🔄 Обновить", f"refresh:{mode}:{page}")],
        [BACK]))


def card(group, selected, timer, mode, page) -> Screen:
    cat, sub = group.key
    now = time.time()
    lines = [f"🎮 <b>{esc(group.game, 50)}</b>\n{esc(group.name, 50)}", ""]
    if group.raisable:
        lines.append("Автоподнятие: " + ("✅ включено" if group.key in selected else "⬜ выключено"))
        lines.append("Таймер игры: " + timer_label(timer, now))
        if timer["last_raised_at"]:
            lines.append(f"Поднято {duration(now - timer['last_raised_at'])} назад")
        if timer["last_error"]:
            lines.append("Ошибка: " + esc(timer["last_error"], 90))
    else:
        lines.append("Валютные предложения FunPay не поднимаются.")
    lines.append(f"\n<b>Лоты ({len(group.lots)}):</b>")
    links = []
    section = "lots" if group.raisable else "chips"
    for index, lot in enumerate(group.lots[:LOTS_PER_CARD], 1):
        lines.append(f"{index}. {esc(lot.title, 55)} — <b>{lot.price:g} ₽</b>")
        if lot.id.isdigit():
            links.append(InlineKeyboardButton(
                text=f"🔗 {index}", url=f"https://funpay.com/{section}/offer?id={lot.id}"))
    if len(group.lots) > LOTS_PER_CARD:
        lines.append(f"…и ещё {len(group.lots) - LOTS_PER_CARD}")
    actions = []
    if group.raisable:
        toggle = "⬜ Выключить" if group.key in selected else "✅ Включить"
        actions = [btn(toggle, f"tc:{cat}:{sub}:{mode}:{page}"),
                   btn("⚡ Поднять сейчас", f"now:{cat}:{sub}:{mode}:{page}")]
    return Screen("card", "\n".join(lines), kb(
        actions, links[:4], links[4:], [btn("⬅️ К списку", f"lots:{mode}:{page}"), BACK]))


def settings(*, account, notify) -> Screen:
    text = ("⚙️ <b>Настройки</b>\n\n"
            f"FunPay: {'🟢 ' + esc(account) if account else '🔴 не подключён'}\n"
            f"Уведомления: {NOTIFY_LABELS[notify]}\n\n"
            "golden_key хранится зашифрованным, сообщение с ним удаляется.")
    return Screen("settings", text, kb(
        [btn("🔑 Ввести golden_key", "key")],
        [btn("🩺 Проверить подключение", "check")],
        [btn(("• " if key == notify else "") + f"🔔 {label.capitalize()}", f"notify:{key}")
         for key, label in NOTIFY_LABELS.items()],
        [btn("🗑 Отключить аккаунт", "forget")] if account else [],
        [BACK]))


def confirm(question, yes_data, no_data) -> Screen:
    return Screen("settings", question, kb([btn("Да", yes_data), btn("Нет", no_data)]))


def prompt(image, text, back) -> Screen:
    return Screen(image, text, kb([btn("✖️ Отмена", back)]))


def stats(history, day) -> Screen:
    lines = ["📊 <b>История</b>", "",
             f"За 24 часа: поднятий {day.get('ok', 0)}, ошибок {day.get('error', 0)}", ""]
    for ts, name, status, detail in history:
        mark = "✅" if status == "ok" else "⚠️"
        line = f"{mark} {time.strftime('%d.%m %H:%M', time.gmtime(ts))} {esc(name, 30)}"
        if detail:
            line += f" — {esc(detail, 45)}"
        lines.append(line)
    if not history:
        lines.append("Пока ничего не поднимали.")
    else:
        lines.append("\nВремя UTC.")
    return Screen("stats", "\n".join(lines), kb([btn("🔄 Обновить", "stats"), BACK]))


HELP = """❓ <b>Что умеет бот</b>

📦 <b>Мои лоты</b>: нажми на группу, чтобы включить или выключить. ℹ️ открывает лоты, цены и ссылки.
⚡ <b>Поднять сейчас</b>: не ждать очереди. Кулдаун FunPay не обходится.
🔎 <b>Поиск</b>: по игре, разделу или названию лота.
☑️ <b>Включить/выключить все</b>: действует на то, что видно в фильтре или поиске.
💤 <b>Пауза 1/3/8 ч</b>: поднятие само включится после паузы.
🔔 <b>Уведомления</b>: все, только ошибки или никаких.
📊 <b>История</b>: что и когда поднялось, какие были ошибки.
🩺 <b>Проверка подключения</b>: жив ли golden_key и сколько лотов видно.

Команды: /start /lots /cancel"""


def help_screen() -> Screen:
    return Screen("help", HELP, kb([BACK]))
