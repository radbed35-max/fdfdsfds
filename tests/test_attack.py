"""Атака на бота: чужие пользователи, подделанные кнопки, инъекции, гонки, мусор вместо данных."""
import asyncio
import logging

import pytest

from .fakes import ADMIN, GOLDEN_KEY, Client


@pytest.mark.parametrize("user_id,chat", [(666, "private"), (ADMIN, "group"), (666, "group")])
def test_strangers_and_groups_get_nothing(bot, run, user_id, chat):
    enemy = Client(bot.app, bot.tg, user_id, chat)
    bot.app.storage.select([(55, 300)], True)
    for text in ("/start", "/lots", "/cancel", GOLDEN_KEY, "привет"):
        run(enemy.say(text))
    for data in ("start", "key", "forget!", "now:55:300:all:0", "bulk:off!:all"):
        run(enemy.press(data))
    assert bot.tg.calls == [] and bot.funpay.raise_requests == []
    assert bot.app.gateway.connected and not bot.app.bumper.enabled


@pytest.mark.parametrize("data", [
    "", "lots:all:-1", "lots:all:99999999999999999999", "lots:all:1e9", "tg:1:2:all:0",
    "tg:41:210:all:0:extra", "tg:41'; DROP TABLE settings;--:210:all:0", "now:999999:1:all:0",
    "now:41:-210:all:0", "pause:999999", "notify:hack", "bulk:drop:all", "card:41:210:../..:0",
    "products_page:abc", "tg:١:٢:all:0", "x" * 64])
def test_forged_buttons_do_nothing(bot, run, data):
    run(bot.press(data))
    assert bot.funpay.raise_requests == [] and bot.app.storage.selected() == set()
    assert bot.app.bumper.paused_until == 0 and bot.app.storage.get("notify", "all") == "all"
    assert bot.app.storage.get("golden_key_enc")


@pytest.mark.parametrize("query", ["<b>", "</code><a href=x>", "' OR 1=1 --", "%s{0}", "а" * 4000, "\u202e💣"])
def test_search_injection(bot, run, query):
    run(bot.press("search"))
    run(bot.say(query))
    assert "Мои лоты" in bot.tg.text and "<a href" not in bot.tg.text


def test_double_click_raise_sends_one_bulk(bot, run):
    """Десять одновременных нажатий не должны превратиться в десять запросов."""
    async def spam():
        await asyncio.gather(*(bot.press("now:55:300:all:0") for _ in range(10)))
    run(spam())
    assert len(bot.funpay.raise_requests) <= 2


def test_stop_during_tick_stops_further_raises(bot, run):
    bot.app.storage.select([(41, 210), (55, 300)], True)
    bot.app.bumper.start()

    async def stop(kind, text):
        bot.app.bumper.stop()
    bot.app.bumper.notify = stop
    run(bot.app.bumper.tick())
    assert len(bot.funpay.raise_requests) == 1


def test_secrets_never_reach_logs_or_chat(bot, run, caplog):
    caplog.set_level(logging.DEBUG)
    bot.funpay.fail_mode = "500"
    bot.app.storage.select([(55, 300)], True)
    for data in ("check", "lots:all:0", "settings"):
        run(bot.press(data))
    run(bot.press("key"))
    run(bot.say(GOLDEN_KEY))
    sent = " ".join(str(getattr(c, "text", "")) + str(getattr(c, "caption", "")) for c in bot.tg.calls)
    ours = " ".join(r.getMessage() for r in caplog.records if r.name.startswith("funbot"))
    assert GOLDEN_KEY not in sent + ours


def test_secret_pasted_at_wrong_moment_is_deleted(bot, run):
    run(bot.say(GOLDEN_KEY))
    run(bot.press("search"))
    run(bot.say(GOLDEN_KEY))
    assert bot.tg.deleted == 2


def test_command_is_not_taken_as_key(bot, run):
    run(bot.press("key"))
    run(bot.say("/start"))
    assert bot.tg.deleted == 0 and "Auto Bump" in bot.tg.text


def test_pressing_another_button_cancels_key_input(bot, run):
    run(bot.press("key"))
    run(bot.press("home"))
    run(bot.say("обычное сообщение"))
    assert bot.tg.deleted == 0 and "Auto Bump" in bot.tg.text


@pytest.mark.parametrize("key", ["paused_until", "golden_key_enc", "notify", "autobump_enabled"])
def test_corrupted_database_values(bot, make_app, run, key):
    """Испорченная запись в базе не должна ронять бота."""
    bot.app.storage.set(key, "мусор")
    app, tg = make_app()
    run(app.restore_connection())
    client = Client(app, tg)
    run(client.say("/start"))
    run(client.press("settings"))
    run(client.press("start"))
    run(app.bumper.tick())
    assert tg.calls


def test_changed_funpay_markup(bot, run):
    bot.funpay.fail_mode = "garbage"
    run(bot.press("refresh:all:0"))
    assert bot.tg.toast


def test_huge_shop(bot, run):
    bot.funpay.games = {i: (f"Игра {i} <&>" * 4, {("lots", 1000 + i): "Раздел " * 20}) for i in range(1, 201)}
    bot.funpay.lots = {("lots", 1000 + i): [(i * 100 + j, "Т" * 500, 1) for j in range(30)] for i in range(1, 201)}
    bot.app.gateway.account = None
    run(bot.app.gateway.connect(GOLDEN_KEY))
    for data in ("lots:all:0", "lots:all:33", "card:1:1001:all:0", "bulk:on:all"):
        run(bot.press(data))
    assert len(bot.app.storage.selected()) == 200


def test_stale_search_screen_cannot_enable_everything(bot, run):
    run(bot.press("search"))
    run(bot.say("immortal"))
    run(bot.say("/start"))
    run(bot.press("bulk:on:find"))
    assert bot.app.storage.selected() == set()
