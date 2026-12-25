"""Бот целиком: сообщения и нажатия проходят через настоящий диспетчер aiogram."""
from aiogram.methods import SendPhoto

from .fakes import GOLDEN_KEY, Client


def press(run, bot, data):
    run(bot.press(data))


def test_start_and_every_screen(bot, run):
    run(bot.say("/start"))
    assert "Seller" in bot.tg.text
    for data in ("lots:all:0", "card:41:210:all:0", "stats", "settings", "help", "home"):
        press(run, bot, data)
    assert bot.tg.buttons[0] == "lots:all:0"


def test_connect_via_chat(make_app, funpay, run):
    app, tg = make_app()
    bot = Client(app, tg)
    press(run, bot, "lots:all:0")
    assert "Сначала подключи" in tg.toast
    press(run, bot, "key")
    run(bot.say("коротко"))
    assert "не похоже" in tg.text and tg.deleted == 1
    run(bot.say("/cancel"))
    assert "Отменено" in tg.text                 # в старом коде /cancel считался ключом
    press(run, bot, "key")
    run(bot.say("b" * 32))
    assert "Не удалось" in tg.text
    run(bot.say(GOLDEN_KEY))
    assert "Подключён аккаунт Seller" in tg.text and tg.deleted == 3
    assert app.load_key() == GOLDEN_KEY


def test_lot_menu(bot, run):
    press(run, bot, "lots:all:0")
    assert "Групп: 4" in bot.tg.text
    press(run, bot, "tg:41:210:all:0")
    assert bot.app.storage.selected() == {(41, 210)} and bot.tg.toast == "Включено"
    press(run, bot, "tg:41:-210:all:0")
    assert "Валют" in bot.tg.toast and len(bot.app.storage.selected()) == 1
    press(run, bot, "bulk:on:all")
    assert bot.app.storage.selected() == {(41, 210), (41, 211), (55, 300)}
    press(run, bot, "bulk:off:all")
    assert len(bot.app.storage.selected()) == 3    # сначала подтверждение
    press(run, bot, "bulk:off!:all")
    assert not bot.app.storage.selected()


def test_search_and_bulk_on_search(bot, run):
    press(run, bot, "search")
    run(bot.say("immortal"))
    assert "найдено: 1" in bot.tg.text
    press(run, bot, "bulk:on:find")
    assert bot.app.storage.selected() == {(41, 210)}


def test_card_raise_now(bot, run):
    press(run, bot, "now:41:211:all:0")
    assert bot.tg.toast == "✅ Лоты подняты" and bot.funpay.raise_requests == [(41, [211])]
    press(run, bot, "now:41:211:all:0")
    assert "подождать" in bot.tg.toast and len(bot.funpay.raise_requests) == 2
    press(run, bot, "now:41:211:all:0")             # кулдаун уже известен: FunPay не дёргаем
    assert "подождать" in bot.tg.toast and len(bot.funpay.raise_requests) == 2
    assert "&lt;b&gt;" not in bot.tg.text
    press(run, bot, "card:55:300:all:0")
    assert "AWP &lt;b&gt;Asiimov&lt;/b&gt; &amp; co" in bot.tg.text


def test_start_stop_pause_notify(bot, run, clock):
    press(run, bot, "start")
    assert "включи хотя бы" in bot.tg.toast and not bot.app.bumper.enabled
    press(run, bot, "tg:55:300:all:0")
    press(run, bot, "start")
    assert bot.app.bumper.active
    press(run, bot, "pause:3")
    run(bot.app.bumper.tick())
    assert not bot.funpay.raise_requests and "пауза" in bot.tg.text
    clock.advance(3 * 3600 + 1)
    press(run, bot, "notify:errors")
    sent = len(bot.tg.of(SendPhoto))
    run(bot.app.bumper.tick())
    assert bot.funpay.raise_requests and len(bot.tg.of(SendPhoto)) == sent
    press(run, bot, "stats")
    assert "поднятий 1" in bot.tg.text
    press(run, bot, "stop")
    assert not bot.app.bumper.enabled


def test_check_and_forget(bot, run):
    press(run, bot, "check")
    assert "лотов: 5" in bot.tg.toast
    press(run, bot, "forget")
    assert bot.app.gateway.connected
    press(run, bot, "forget!")
    assert not bot.app.gateway.connected and bot.app.load_key() is None


def test_button_under_very_old_message_sends_new_panel(bot, run):
    run(bot.press("settings", date=0))
    assert isinstance(bot.tg.calls[-1], SendPhoto) and "Настройки" in bot.tg.text
