"""Обёртка над FunPayAPI: подключение, лоты, поднятие. Все сетевые вызовы идут в потоке."""
import asyncio
import logging
import time
from dataclasses import dataclass, field

from FunPayAPI import Account, enums, exceptions
from FunPayAPI.common.utils import parse_wait_time

logger = logging.getLogger(__name__)

SESSION_TTL = 40 * 60   # FunPay просит обновлять PHPSESSID раз в 40-60 минут
LOTS_TTL = 120          # чтобы каждое нажатие кнопки не дёргало FunPay
REJECTED_RETRY = 3600   # отклонённый запрос не повторяем каждые 5 минут


@dataclass
class Lot:
    id: str
    title: str
    price: float
    server: str | None = None


@dataclass
class Group:
    category_id: int
    subcategory_id: int
    game: str
    name: str
    raisable: bool
    lots: list[Lot] = field(default_factory=list)

    @property
    def key(self):
        return self.category_id, self.subcategory_id


@dataclass
class RaiseResult:
    status: str             # ok | wait | error | auth
    wait: int = 0           # для error: через сколько повторить (0 = как обычно)
    message: str = ""


class NotConnected(Exception):
    pass


class FunPayGateway:
    def __init__(self, account_factory=Account, clock=time.time):
        self.account_factory = account_factory
        self.clock = clock
        self.account = None
        self._lock = asyncio.Lock()
        self._groups: list[Group] | None = None
        self._groups_at = 0.0

    @property
    def connected(self):
        return self.account is not None

    async def connect(self, golden_key: str) -> str:
        async with self._lock:
            account = await asyncio.to_thread(lambda: self.account_factory(golden_key).get())
            self.account = account
            self._groups = None
            return account.username

    def disconnect(self):
        self.account = None
        self._groups = None

    def _refresh_session(self):
        if self.clock() - (self.account.last_update or 0) > SESSION_TTL:
            self.account.get(update_phpsessid=True)

    async def groups(self, force=False) -> list[Group]:
        async with self._lock:
            if not self.account:
                raise NotConnected
            if force or self._groups is None or self.clock() - self._groups_at > LOTS_TTL:
                self._groups = await asyncio.to_thread(self._load_groups)
                self._groups_at = self.clock()
            return self._groups

    def _load_groups(self) -> list[Group]:
        self._refresh_session()
        groups: dict[tuple, Group] = {}
        for lot in self.account.get_user(self.account.id).get_lots():
            sub = lot.subcategory
            if not sub:
                continue
            raisable = sub.type is enums.SubCategoryTypes.COMMON
            # у валюты (chips) своя нумерация: отрицательный id не пересечётся с лотами
            sub_id = sub.id if raisable else -sub.id
            key = (sub.category.id, sub_id)
            group = groups.get(key) or groups.setdefault(
                key, Group(*key, sub.category.name.strip(), sub.name.strip(), raisable))
            group.lots.append(Lot(str(lot.id), (lot.description or "Без названия").strip(),
                                  lot.price, lot.server))
        return sorted(groups.values(), key=lambda g: (g.game.lower(), g.name.lower(), g.key))

    async def raise_lots(self, category_id: int, subcategory_ids: list[int]) -> RaiseResult:
        """FunPay держит один таймер на игру, поэтому все подкатегории идут одним запросом."""
        async with self._lock:
            if not self.account:
                raise NotConnected
            return await asyncio.to_thread(self._raise, category_id, subcategory_ids)

    def _raise(self, category_id, subcategory_ids) -> RaiseResult:
        try:
            self._refresh_session()
            category = self.account.get_category(category_id)
            common = enums.SubCategoryTypes.COMMON
            subs = [s for s in subcategory_ids if category and category.get_subcategory(common, s)]
            if not subs:
                return RaiseResult("error", message="Подкатегория не найдена на FunPay")
            self.account.raise_lots(category_id=category_id, subcategories=subs)
            return RaiseResult("ok")
        except exceptions.RaiseError as error:
            if error.wait_time is not None:
                return RaiseResult("wait", wait=int(error.wait_time))
            return RaiseResult("error", message=_funpay_message(error))
        except exceptions.UnauthorizedError:
            return RaiseResult("auth", message="FunPay не принял golden_key")
        except exceptions.RequestFailedError as error:
            return _rejected(category_id, error)
        except Exception as error:  # сеть, изменившаяся вёрстка и т.п.
            logger.warning("Ошибка поднятия %s: %s", category_id, type(error).__name__)
            return RaiseResult("error", message=f"Сбой связи с FunPay ({type(error).__name__})")


def _rejected(category_id, error) -> RaiseResult:
    """FunPay ответил не кодом 200: показываем то, что он прислал, без догадок."""
    status = error.status_code
    logger.warning("FunPay отклонил поднятие %s: код %s", category_id, status)
    try:
        message = str(error.response.json().get("msg") or "")
    except (ValueError, AttributeError):
        message = ""
    if "Подождите" in message:
        try:
            return RaiseResult("wait", wait=parse_wait_time(message))
        except (ValueError, IndexError):
            pass
    text = f"FunPay отклонил запрос (код {status})"
    text += f": {message[:120]}" if message else ", причину и время ожидания не прислал"
    # 5xx обычно проходит сам, а на отказ 4xx частые повторы только вредят
    return RaiseResult("error", wait=REJECTED_RETRY if status < 500 else 0, message=text)


def _funpay_message(error) -> str:
    try:
        return str(error.response.json().get("msg") or "FunPay отклонил поднятие")[:150]
    except ValueError:
        return "FunPay отклонил поднятие"
