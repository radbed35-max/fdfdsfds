"""Логика автоподнятия: что, когда и как поднимать."""
import asyncio
import logging
import time

from .funpay import FunPayGateway, NotConnected, RaiseResult
from .storage import Storage

logger = logging.getLogger(__name__)

MIN_WAIT = 30           # FunPay может ответить «0 секунд», не долбим без паузы
NOTIFY_MODES = ("all", "errors", "off")


class Bumper:
    def __init__(self, storage: Storage, gateway: FunPayGateway, notify=None,
                 interval=300, pause=3.0, clock=time.time):
        self.storage, self.gateway = storage, gateway
        self.notify = notify            # async (kind: "ok"|"error", text)
        self.interval, self.pause, self.clock = interval, pause, clock
        self._lock = asyncio.Lock()

    @property
    def enabled(self) -> bool:
        return self.storage.get("autobump_enabled", "0") == "1"

    @property
    def paused_until(self) -> float:
        return float(self.storage.get("paused_until", 0))

    def start(self):
        self.storage.set("autobump_enabled", "1")
        self.storage.delete("paused_until")
        self.storage.reset_checks()

    def stop(self):
        self.storage.set("autobump_enabled", "0")
        self.storage.delete("paused_until")

    def snooze(self, hours: int):
        self.storage.set("paused_until", self.clock() + hours * 3600)

    @property
    def active(self) -> bool:
        return self.enabled and self.clock() >= self.paused_until

    def due(self, category_id: int) -> bool:
        timer = self.storage.timer(category_id)
        return self.clock() >= max(timer["cooldown_until"], timer["next_check_at"])

    async def plan(self) -> dict[int, tuple[str, list[int]]]:
        """{категория: (игра, [выбранные подкатегории с лотами])}"""
        selected = self.storage.selected()
        result: dict[int, tuple[str, list[int]]] = {}
        for group in await self.gateway.groups():
            if group.raisable and group.key in selected:
                result.setdefault(group.category_id, (group.game, []))[1].append(group.subcategory_id)
        return result

    async def raise_category(self, category_id: int, game: str, subs: list[int],
                             force=False) -> RaiseResult | None:
        """force (кнопка «поднять сейчас») игнорирует паузу после ошибок, но не кулдаун FunPay."""
        async with self._lock:
            now = self.clock()
            timer = self.storage.timer(category_id)
            if now < timer["cooldown_until"]:
                return RaiseResult("wait", wait=int(timer["cooldown_until"] - now))
            if not force and now < timer["next_check_at"]:
                return None
            result = await self.gateway.raise_lots(category_id, subs)
            await self._apply(category_id, game, result, timer["last_error"])
            return result

    async def _apply(self, category_id, game, result: RaiseResult, previous_error: str):
        now = self.clock()
        if result.status == "ok":
            self.storage.save_timer(category_id, cooldown_until=0, next_check_at=now + self.interval,
                                    last_raised_at=now, last_error="")
            self.storage.add_history(game, "ok")
            await self._tell("ok", game)
        elif result.status == "wait":
            until = now + max(result.wait, MIN_WAIT)
            self.storage.save_timer(category_id, cooldown_until=until, next_check_at=until + 5,
                                    last_error="")
        else:
            self.storage.save_timer(category_id, cooldown_until=0, next_check_at=now + self.interval,
                                    last_error=result.message)
            # одна и та же ошибка не присылается каждые 5 минут
            if result.message != previous_error:
                self.storage.add_history(game, "error", result.message)
                await self._tell("error", f"{game}: {result.message}")

    async def _tell(self, kind, text):
        mode = self.storage.get("notify", "all")
        if not self.notify or mode == "off" or (mode == "errors" and kind == "ok"):
            return
        try:
            await self.notify(kind, text)
        except Exception:
            logger.exception("Не удалось отправить уведомление")

    async def tick(self):
        if not self.active or not self.gateway.connected:
            return
        try:
            plan = await self.plan()
        except NotConnected:
            return
        for category_id, (game, subs) in plan.items():
            if not self.active or not self.gateway.connected:
                break
            if not self.due(category_id):
                continue
            try:
                await self.raise_category(category_id, game, subs)
            except NotConnected:
                break
            await asyncio.sleep(self.pause)

    async def run(self):
        delay = 5
        while True:
            try:
                await self.tick()
                delay = 5
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Ошибка фонового цикла")
                delay = min(delay * 2, 300)   # FunPay лежит: не стучимся каждые 5 секунд
            await asyncio.sleep(delay)
