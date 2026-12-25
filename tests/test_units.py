"""Тесты каждого модуля по отдельности."""
import logging
import sqlite3

import pytest

from funbot import ui
from funbot.config import Config
from funbot.funpay import Group, Lot
from funbot.security import KeyVault, RedactingFormatter, is_valid_golden_key
from funbot.storage import Storage

from .fakes import BOT_TOKEN, GOLDEN_KEY


# config
def test_config_reads_env(tmp_path):
    c = Config.from_env({"BOT_TOKEN": " t ", "ADMIN_ID": "1, 2", "DATA_DIR": str(tmp_path),
                         "CHECK_INTERVAL": "1"})
    assert (c.bot_token, c.admin_ids, c.check_interval) == ("t", {1, 2}, 60)


@pytest.mark.parametrize("env", [{}, {"BOT_TOKEN": "t"}, {"BOT_TOKEN": "t", "ADMIN_ID": "abc"},
                                 {"BOT_TOKEN": "t", "ADMIN_ID": "-1"}])
def test_config_rejects_bad_env(env):
    with pytest.raises(SystemExit):
        Config.from_env(env)


# storage
def test_storage_selection_timers_history(tmp_path):
    s = Storage(tmp_path / "a.db", clock=lambda: 100)
    s.select([(1, 2), (1, 3), (1, 2)], True)
    s.select([(1, 3)], False)
    assert s.selected() == {(1, 2)}
    s.save_timer(1, cooldown_until=50, last_error="x")
    s.save_timer(1, next_check_at=70)
    assert s.timer(1)["cooldown_until"] == 50 and s.timer(1)["next_check_at"] == 70
    s.reset_checks()
    assert s.timer(1)["next_check_at"] == 50 and s.timer(1)["last_error"] == ""
    for _ in range(520):
        s.add_history("g", "ok")
    assert len(s.history(1000)) == 500
    assert s.stats_since(0) == {"ok": 500}
    assert oct((tmp_path / "a.db").stat().st_mode & 0o777) == "0o600"


# security
def test_golden_key_validation():
    assert is_valid_golden_key(GOLDEN_KEY)
    for bad in ("", "a" * 31, "a" * 33, "a" * 31 + ";", "a" * 16 + "\r\nX-Evil: 1", None):
        assert not is_valid_golden_key(bad)


def test_vault_roundtrip_and_wrong_secret(tmp_path):
    vault = KeyVault(tmp_path)
    token = vault.encrypt(GOLDEN_KEY)
    assert GOLDEN_KEY not in token and vault.decrypt(token) == GOLDEN_KEY
    assert oct((tmp_path / "secret.key").stat().st_mode & 0o777) == "0o600"
    assert KeyVault(tmp_path, "other").decrypt(token) is None
    assert vault.decrypt("мусор") is None


def test_logs_are_redacted():
    RedactingFormatter.secrets.add(GOLDEN_KEY)
    formatter = RedactingFormatter("%(message)s")
    try:
        raise ValueError(f"cookie golden_key=zzz123; PHPSESSID=abc {BOT_TOKEN} {GOLDEN_KEY}")
    except ValueError:
        import sys
        record = logging.LogRecord("x", 40, "f", 1, "fail", None, sys.exc_info())
    out = formatter.format(record).split("ValueError: ")[-1]
    assert out == "cookie golden_key=***; PHPSESSID=*** *** ***"


# ui
def groups(n=20, lots=30, name="Очень длинное название <раздела> & игры " * 5):
    return [Group(i, i, name, name, True, [Lot(str(j), name, 1.5) for j in range(lots)])
            for i in range(1, n + 1)]


def test_screens_fit_telegram_limits_with_hostile_names():
    from aiogram.methods import SendPhoto

    from .fakes import check_telegram_limits
    gs = groups()
    timers = {g.category_id: {"cooldown_until": 9e12, "next_check_at": 0, "last_raised_at": 1,
                              "last_error": "<" * 300} for g in gs}
    screens = [ui.lots(gs, set(), timers, "all", 0),
               ui.lots(gs, {g.key for g in gs}, timers, "on", 3),
               ui.lots(gs, set(), timers, "find", 0, "<" * 40),
               ui.card(gs[0], set(), timers[1], "all", 0),
               ui.stats([(0, "<" * 100, "error", "&" * 200)] * 8, {"error": 8}),
               ui.home(account="<a>" * 50, enabled=True, paused_until=9e12, selected=5,
                       notice="<" * 500),
               ui.settings(account="<x>", notify="all"), ui.help_screen()]
    for screen in screens:
        check_telegram_limits(SendPhoto(chat_id=1, photo="x", caption=screen.text,
                                        reply_markup=screen.keyboard))


def test_paging_is_clamped():
    gs = groups(13, 1, "n")
    timers = {g.category_id: {"cooldown_until": 0, "next_check_at": 0, "last_raised_at": 0,
                              "last_error": ""} for g in gs}
    last = ui.lots(gs, set(), timers, "all", 999)
    assert [b.text for r in last.keyboard.inline_keyboard for b in r if b.callback_data == "noop"] == ["3/3"]
