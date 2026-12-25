import asyncio
import time

import pytest

from funbot.app import App
from funbot.config import Config

from .fakes import ADMIN, BOT_TOKEN, GOLDEN_KEY, Client, FakeFunPay, FakeTelegram


class Clock:
    def __init__(self):
        self.value = time.time()

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


@pytest.fixture(autouse=True)
def no_swallowed_errors(caplog):
    """Обработчик ошибок бота не должен молча прятать падения в тестах."""
    yield
    assert not [r for r in caplog.get_records("call") if r.getMessage() == "Ошибка обработчика"]


@pytest.fixture
def run():
    with asyncio.Runner() as runner:
        yield runner.run


@pytest.fixture
def funpay(monkeypatch):
    fake = FakeFunPay()
    fake.install(monkeypatch)
    yield fake
    fake.close()


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def make_app(tmp_path, clock):
    def make():
        telegram = FakeTelegram()
        app = App(Config(BOT_TOKEN, frozenset({ADMIN}), tmp_path, request_pause=0), session=telegram)
        app.bumper.clock = app.storage.clock = app.gateway.clock = clock
        return app, telegram
    return make


@pytest.fixture
def bot(make_app, funpay, clock, run):
    """Приложение с подключённым (поддельным) FunPay."""
    funpay.now = clock
    app, telegram = make_app()
    run(app.gateway.connect(GOLDEN_KEY))
    app.save_key(GOLDEN_KEY)
    client = Client(app, telegram)
    client.funpay = funpay
    return client
