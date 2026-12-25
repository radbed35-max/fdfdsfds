"""Настоящая библиотека FunPayAPI против поддельного сайта FunPay: подключение и поднятие."""
import pytest
from aiogram.methods import SendPhoto

from funbot.funpay import NotConnected

from .fakes import GOLDEN_KEY, Client


def test_connect_and_read_lots(bot, run):
    groups = run(bot.app.gateway.groups())
    assert [(g.game, g.name, len(g.lots), g.raisable) for g in groups] == [
        ("CS2", "Скины", 1, True), ("Dota 2", "Аккаунты", 2, True),
        ("Dota 2", "Валюта", 1, False), ("Dota 2", "Услуги", 1, True)]
    assert len({g.key for g in groups}) == 4      # валюта 210 не слилась с лотами 210


def test_wrong_key_is_rejected(make_app, funpay, run):
    app, _ = make_app()
    with pytest.raises(Exception):
        run(app.gateway.connect("b" * 32))
    assert not app.gateway.connected
    with pytest.raises(NotConnected):
        run(app.gateway.groups())


def test_raise_one_request_per_game_then_cooldown(bot, run, clock):
    app, funpay = bot.app, bot.funpay
    app.storage.select([(41, 210), (41, 211), (55, 300), (41, -210)], True)
    app.bumper.start()
    run(app.bumper.tick())
    assert sorted(funpay.raise_requests) == [(41, [210, 211]), (55, [300])]
    assert app.storage.stats_since(0) == {"ok": 2}
    assert len(bot.tg.of(SendPhoto)) == 2
    run(app.bumper.tick())                       # интервал проверки ещё не прошёл
    assert len(funpay.raise_requests) == 2
    clock.advance(301)
    run(app.bumper.tick())                       # FunPay отвечает «Подождите 3 часа»
    timer = app.storage.timer(41)
    assert timer["cooldown_until"] - clock() == 3 * 3600 and not timer["last_error"]
    assert len(bot.tg.of(SendPhoto)) == 2        # кулдаун не спамит
    clock.advance(4 * 3600)
    run(app.bumper.tick())
    assert app.storage.stats_since(0) == {"ok": 4}


@pytest.mark.parametrize("mode,expected", [
    ("refuse", "Поднятие недоступно"), ("500", "код 500"), ("logout", "golden_key")])
def test_failures_are_reported_once(bot, run, clock, mode, expected):
    app = bot.app
    app.storage.select([(55, 300)], True)
    app.bumper.start()
    run(app.gateway.groups())
    bot.funpay.fail_mode = mode
    app.gateway._groups_at = clock() + 10 ** 6   # список лотов в кэше, ломается само поднятие
    for _ in range(3):
        run(app.bumper.tick())
        clock.advance(301)
    assert len(bot.tg.of(SendPhoto)) == 1 and expected in bot.tg.text
    bot.funpay.fail_mode = None
    run(app.bumper.tick())
    assert app.storage.timer(55)["last_error"] == "" and "Лоты подняты" in bot.tg.text


def test_session_is_refreshed(bot, run, clock):
    before = bot.app.gateway.account.last_update
    clock.advance(3600)
    run(bot.app.gateway.groups(force=True))
    assert bot.app.gateway.account.last_update >= before


def test_key_survives_restart(bot, make_app, run):
    app, _ = make_app()
    run(app.restore_connection())
    assert app.gateway.account.username == "Seller"
    assert GOLDEN_KEY.encode() not in (app.config.data_dir / "funpay_bot.db").read_bytes()


def test_old_plaintext_database_is_migrated(make_app, funpay, run, tmp_path):
    import sqlite3
    db = sqlite3.connect(tmp_path / "funpay_bot.db")
    db.executescript(f"""CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
        INSERT INTO settings VALUES ('golden_key','{GOLDEN_KEY}'), ('autobump_enabled','1');
        CREATE TABLE selected_categories (category_id INTEGER, subcategory_id INTEGER,
        PRIMARY KEY(category_id, subcategory_id)); INSERT INTO selected_categories VALUES (55,300);""")
    db.commit()
    db.close()
    app, _ = make_app()
    run(app.restore_connection())
    assert app.gateway.connected and app.bumper.enabled and app.storage.selected() == {(55, 300)}
    assert GOLDEN_KEY.encode() not in (tmp_path / "funpay_bot.db").read_bytes()


def test_dead_key_is_reported_even_without_cached_lots(bot, run, clock):
    bot.app.storage.select([(55, 300)], True)
    bot.app.bumper.start()
    bot.funpay.fail_mode = "logout"
    for _ in range(3):
        clock.advance(301)
        with pytest.raises(Exception):
            run(bot.app.bumper.tick())
    assert len(bot.tg.of(SendPhoto)) == 1 and "golden_key" in bot.tg.text


def test_cooldowns_reset_for_another_account(bot, run, clock):
    bot.app.account_changed()
    bot.app.storage.save_timer(55, cooldown_until=clock() + 9999)
    bot.funpay.user_id = 8
    run(bot.press("key"))
    run(bot.say(GOLDEN_KEY))
    assert bot.app.storage.timer(55)["cooldown_until"] == 0


def test_app_starts_polls_and_stops(bot, make_app, run):
    """Настоящий путь запуска: восстановление ключа, команды меню, фоновые задачи, polling."""
    import asyncio
    app, tg = make_app()

    async def scenario():
        task = asyncio.create_task(app.run())
        await asyncio.sleep(1)
        await app.dp.stop_polling()
        await asyncio.wait_for(task, 10)
    run(scenario())
    names = {type(c).__name__ for c in tg.calls}
    assert {"SetMyCommands", "SetMyDescription", "GetUpdates"} <= names and app.gateway.connected


def test_rejected_raise_shows_code_and_retries_hourly(bot, run, clock):
    bot.app.storage.select([(55, 300)], True)
    bot.app.bumper.start()
    bot.funpay.fail_mode = "428"
    run(bot.app.bumper.tick())
    assert "код 428" in bot.tg.text and "Сбой связи" not in bot.tg.text
    clock.advance(301)
    run(bot.app.bumper.tick())
    assert len(bot.funpay.raise_requests) == 1
    clock.advance(3600)
    run(bot.app.bumper.tick())
    assert len(bot.funpay.raise_requests) == 2


def test_cooldown_sent_with_error_code_is_a_cooldown(bot, run, clock):
    bot.funpay.fail_mode = "429wait"
    run(bot.press("now:55:300:all:0"))
    assert bot.tg.toast == "⏳ FunPay просит подождать 2 ч 0 мин"
