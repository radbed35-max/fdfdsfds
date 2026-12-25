"""Искусственная среда: поддельный сайт FunPay (настоящий HTTP) и поддельный Telegram."""
import asyncio
import html
import json
import re
import threading
import time
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import requests
from aiogram.client.session.base import BaseSession
from aiogram.methods import (AnswerCallbackQuery, DeleteMessage, EditMessageMedia, GetMe,
                             GetUpdates, SendPhoto)
from aiogram.types import Chat, Message, PhotoSize, Update, User

GOLDEN_KEY = "a1b2c3d4e5f6g7h8i9j0a1b2c3d4e5f6"
BOT_TOKEN = "123456789:AAFakeTokenFakeTokenFakeTokenFake00"
ADMIN = 1000


class FakeFunPay:
    """Повторяет ту разметку, которую разбирает библиотека FunPayAPI, и кулдаун на игру."""

    def __init__(self):
        self.games = {
            41: ("Dota 2", {("lots", 210): "Аккаунты", ("lots", 211): "Услуги", ("chips", 210): "Валюта"}),
            55: ("CS2", {("lots", 300): "Скины"}),
        }
        self.lots = {
            ("lots", 210): [(1001, "Аккаунт Immortal", 1500), (1002, "Аккаунт Divine", 900)],
            ("lots", 211): [(1003, "Буст MMR", 250)],
            ("chips", 210): [(1004, "Голда", 10)],
            ("lots", 300): [(2001, "AWP <b>Asiimov</b> & co", 4200)],
        }
        self.cooldown = 4 * 3600
        self.raised_at: dict[int, float] = {}
        self.raise_requests = []
        self.fail_mode = None       # None | "500" | "logout" | "refuse" | "garbage" | "428" | "429wait"
        self.user_id = 7
        self.now = time.time
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, body, ctype="text/html; charset=utf-8"):
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Set-Cookie", "PHPSESSID=fakesession; path=/")
                self.end_headers()
                self.wfile.write(body.encode())

            def authorized(self):
                return f"golden_key={GOLDEN_KEY}" in self.headers.get("cookie", "") \
                    and fake.fail_mode != "logout"

            def do_GET(self):
                if fake.fail_mode == "500":
                    return self.reply(500, "boom")
                if fake.fail_mode == "garbage":
                    return self.reply(200, "<html><div class='user-link-name'>x</div></html>")
                if not self.authorized():
                    return self.reply(200, "<html><body>Войти</body></html>")
                if self.path.startswith("/users/"):
                    return self.reply(200, fake.profile_page())
                return self.reply(200, fake.main_page())

            def do_POST(self):
                form = parse_qs(self.rfile.read(int(self.headers["content-length"])).decode())
                if fake.fail_mode == "500":
                    return self.reply(500, "boom")
                if not self.authorized():
                    return self.reply(403, "no")
                if fake.fail_mode == "428":
                    fake.raise_requests.append((int(form["game_id"][0]), []))
                    return self.reply(428, "")
                if fake.fail_mode == "429wait":
                    return self.reply(429, json.dumps({"msg": "Подождите 2 часа."}), "application/json")
                game = int(form["game_id"][0])
                nodes = [int(x) for x in form["node_ids[]"]]
                fake.raise_requests.append((game, nodes))
                self.reply(200, json.dumps(fake.do_raise(game)), "application/json")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def install(self, monkeypatch):
        """Перенаправляет запросы библиотеки с funpay.com на локальный сервер."""
        for verb in ("get", "post"):
            real = getattr(requests, verb)

            def redirected(url, *args, _real=real, **kwargs):
                assert url.startswith("https://funpay.com"), url
                kwargs["proxies"] = {}
                return _real(self.url + url.removeprefix("https://funpay.com").lstrip("/"),
                             *args, **kwargs)

            monkeypatch.setattr(requests, verb, redirected)

    def do_raise(self, game):
        last = self.raised_at.get(game)
        if self.fail_mode == "refuse":
            return {"error": 1, "msg": "Поднятие недоступно"}
        if last is not None and self.now() - last < self.cooldown:
            hours = max(1, int((self.cooldown - (self.now() - last)) // 3600))
            return {"error": 1, "msg": f"Подождите {hours} часа."}
        self.raised_at[game] = self.now()
        return {"error": 0, "msg": "Предложения подняты."}

    def main_page(self):
        games = ""
        for game_id, (title, subs) in self.games.items():
            items = "".join(f'<li><a href="https://funpay.com/{kind}/{sid}/">{name}</a></li>'
                            for (kind, sid), name in subs.items())
            games += (f'<div class="promo-game-item"><div class="game-title" data-id="{game_id}">'
                      f'<a>{title}</a></div><ul>{items}</ul></div>')
        data = html.escape(json.dumps({"userId": self.user_id, "csrf-token": "csrf"}))
        return (f'<html><body data-app-data="{data}"><div class="user-link-name">Seller</div>'
                f'<div class="promo-game-list">{games}</div></body></html>')

    def profile_page(self):
        blocks = ""
        for (kind, sid), lots in self.lots.items():
            items = "".join(
                f'<a class="tc-item" href="https://funpay.com/{kind}/offer?id={lid}">'
                f'<div class="tc-desc-text">{html.escape(name)}</div>'
                + (f'<div class="tc-price" data-s="{price}"></div>' if kind == "lots"
                   else f'<div class="tc-price"><div>{price} ₽</div></div>')
                + "</a>" for lid, name, price in lots)
            blocks += (f'<div><div class="offer-list-title-container"><h3>'
                       f'<a href="https://funpay.com/{kind}/{sid}/">x</a></h3></div>{items}</div>')
        return ('<html><body><div class="user-link-name">Seller</div><span class="mr4">Seller</span>'
                '<div class="avatar-photo" style="background-image: url(/a.png);"></div>'
                f'{blocks}</body></html>')


class _Balanced(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack, self.text = [], ""

    def handle_starttag(self, tag, attrs):
        assert tag in ("b", "i", "code"), f"Telegram не примет тег <{tag}>"
        self.stack.append(tag)

    def handle_endtag(self, tag):
        assert self.stack and self.stack.pop() == tag

    def handle_data(self, data):
        self.text += data


def check_telegram_limits(method):
    """Отклоняет то, что отклонил бы настоящий Bot API."""
    media = getattr(method, "media", None)
    caption = getattr(media, "caption", None) or getattr(method, "caption", None)
    if caption:
        parser = _Balanced()
        parser.feed(caption)
        parser.close()
        assert not parser.stack
        assert len(parser.text.encode("utf-16-le")) // 2 <= 1024, "подпись длиннее 1024"
    if isinstance(method, AnswerCallbackQuery) and method.text:
        assert len(method.text) <= 200
    markup = getattr(method, "reply_markup", None)
    if markup:
        for row in markup.inline_keyboard:
            assert 1 <= len(row) <= 8
            for button in row:
                assert button.text
                if button.callback_data:
                    assert len(button.callback_data.encode()) <= 64
                else:
                    assert re.match(r"https://funpay\.com/(lots|chips)/offer\?id=\d+$", button.url)


class FakeTelegram(BaseSession):
    def __init__(self):
        super().__init__()
        self.calls = []
        self._id = 100

    async def make_request(self, bot, method, timeout=None):
        check_telegram_limits(method)
        self.calls.append(method)
        if isinstance(method, GetMe):
            return User(id=1, is_bot=True, first_name="bot", username="bot")
        if isinstance(method, GetUpdates):
            await asyncio.sleep(0.05)
            return []
        if isinstance(method, (SendPhoto, EditMessageMedia)):
            self._id += 1
            return Message(message_id=self._id, date=0, chat=Chat(id=ADMIN, type="private"),
                           photo=[PhotoSize(file_id="f", file_unique_id="u", width=1, height=1)])
        return True

    async def close(self):
        pass

    async def stream_content(self, *args, **kwargs):
        yield b""

    def of(self, kind):
        return [c for c in self.calls if isinstance(c, kind)]

    @property
    def screen(self):
        """Последний показанный экран: (подпись, клавиатура)."""
        call = next(c for c in reversed(self.calls) if isinstance(c, (SendPhoto, EditMessageMedia)))
        caption = call.caption if isinstance(call, SendPhoto) else call.media.caption
        return caption, call.reply_markup

    @property
    def text(self):
        return self.screen[0]

    @property
    def buttons(self):
        return [b.callback_data for row in self.screen[1].inline_keyboard for b in row
                if b.callback_data]

    @property
    def toast(self):
        return self.of(AnswerCallbackQuery)[-1].text

    @property
    def deleted(self):
        return len(self.of(DeleteMessage))


class Client:
    """Пользователь, который пишет боту и жмёт кнопки."""

    def __init__(self, app, telegram, user_id=ADMIN, chat_type="private"):
        self.app, self.tg = app, telegram
        self.user = User(id=user_id, is_bot=False, first_name="u")
        self.chat = Chat(id=user_id if chat_type == "private" else -5, type=chat_type)
        self.n = 0

    def _message(self, text):
        self.n += 1
        return Message(message_id=self.n, date=int(time.time()), chat=self.chat,
                       from_user=self.user, text=text)

    async def say(self, text):
        self.n += 1
        await self.app.dp.feed_update(self.app.bot, Update(update_id=self.n, message=self._message(text)))

    async def press(self, data, date=None):
        from aiogram.types import CallbackQuery
        message = Message(message_id=100, date=int(time.time()) if date is None else date,
                          chat=self.chat, text="menu")
        query = CallbackQuery(id=str(self.n), from_user=self.user, chat_instance="c", data=data,
                              message=message)
        self.n += 1
        await self.app.dp.feed_update(self.app.bot, Update(update_id=self.n, callback_query=query))
