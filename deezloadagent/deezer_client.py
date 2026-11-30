"""HTTP-клиент публичного Deezer API.

Реализует поиск треков (``/search``) и получение трека по id (``/track/{id}``)
с ретраями, экспоненциальным backoff, учётом ``Retry-After`` и паузой между
последовательными запросами.

Транспорт абстрагирован протоколом :class:`Transport`, что позволяет работать
без внешних зависимостей (fallback на :mod:`urllib`) и легко подменять сеть в
тестах.
"""

from __future__ import annotations

import functools
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol, runtime_checkable

__all__ = [
    "Track",
    "DeezerClient",
    "DeezerError",
    "DeezerRateLimitError",
    "HttpResponse",
    "Transport",
    "RequestsTransport",
    "UrllibTransport",
    "default_transport",
]


logger = logging.getLogger(__name__)

USER_AGENT = "DeezLoadAgent/0.1.0"
# Только явные транзиентные коды: 429 + временные ошибки сервера.
# Остальные 5xx (например, 501 Not Implemented) не имеет смысла ретраить.
RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
# Верхняя граница паузы, задаваемой заголовком ``Retry-After``.
MAX_RETRY_AFTER = 60.0


# --------------------------------------------------------------------------- #
# Модель данных
# --------------------------------------------------------------------------- #
@dataclass
class Track:
    """Найденный трек Deezer.

    :param id: идентификатор трека Deezer.
    :param title: название композиции.
    :param artist: имя исполнителя.
    :param link: каноническая ссылка ``https://www.deezer.com/track/<id>``.
        Независимо от того, что вернул API, значение нормализуется к этому виду
        (query-параметры/utm отбрасываются, при отсутствии ссылки она
        конструируется по ``id``).
    :param album: название альбома (опционально).
    :param duration: длительность в секундах (опционально).
    """

    id: int
    title: str
    artist: str
    link: str
    album: str | None = None
    duration: int | None = None


@dataclass
class HttpResponse:
    """Минимальное представление HTTP-ответа, независимое от транспорта.

    :param status_code: HTTP-код ответа.
    :param text: тело ответа как строка.
    :param headers: заголовки ответа (имена приведены к нижнему регистру).
    """

    status_code: int
    text: str
    headers: dict[str, str] = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# Ошибки
# --------------------------------------------------------------------------- #
class DeezerError(Exception):
    """Общая ошибка клиента Deezer API."""


class DeezerRateLimitError(DeezerError):
    """Исчерпаны ретраи при ответах 429 Too Many Requests."""


# --------------------------------------------------------------------------- #
# Транспорт
# --------------------------------------------------------------------------- #
@runtime_checkable
class Transport(Protocol):
    """Абстракция HTTP-транспорта."""

    def get(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        timeout: float = 10.0,
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        """Выполняет HTTP GET-запрос и возвращает :class:`HttpResponse`."""
        ...


def _normalize_headers(headers: Any) -> dict[str, str]:
    """Приводит заголовки к простому ``dict[str, str]`` с нижним регистром ключей."""
    if not headers:
        return {}
    try:
        items = headers.items()
    except AttributeError:  # pragma: no cover - защита от неожидаемого типа
        return {}
    return {str(key).lower(): str(value) for key, value in items}


class RequestsTransport:
    """Транспорт на базе :class:`requests.Session`.

    ``requests`` импортируется лениво, поэтому отсутствие пакета не ломает
    импорт модуля. Сетевые исключения ``requests`` пробрасываются наружу —
    клиент обрабатывает их как ретраибельные.
    """

    def __init__(self, session: Any | None = None) -> None:
        self._session = session
        self._owns_session = session is None

    def _ensure_session(self) -> Any:
        """Лениво создаёт/возвращает ``requests.Session``."""
        if self._session is None:
            import requests  # ленивый импорт

            self._session = requests.Session()
        return self._session

    def get(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        timeout: float = 10.0,
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        session = self._ensure_session()
        response = session.get(url, params=params, timeout=timeout, headers=headers)
        return HttpResponse(
            status_code=int(response.status_code),
            text=response.text,
            headers=_normalize_headers(getattr(response, "headers", None)),
        )

    def close(self) -> None:
        """Закрывает сессию, если она была создана этим транспортом.

        Внешняя (переданная снаружи) ``requests.Session`` не закрывается —
        её жизненным циклом управляет вызывающая сторона.
        """
        if self._owns_session and self._session is not None:
            self._session.close()
            self._session = None

    def __enter__(self) -> "RequestsTransport":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()


class UrllibTransport:
    """Транспорт на базе stdlib :mod:`urllib.request`.

    Не требует внешних зависимостей. ``HTTPError`` не выбрасывается, а
    преобразуется в :class:`HttpResponse` с соответствующим ``status_code``.
    Сетевые ошибки уровня соединения (``URLError``/``TimeoutError``) пробрасываются.
    """

    def get(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        timeout: float = 10.0,
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        if params:
            query = urllib.parse.urlencode(params, doseq=True)
            separator = "&" if urllib.parse.urlparse(url).query else "?"
            url = f"{url}{separator}{query}"

        request = urllib.request.Request(url, headers=headers or {}, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read()
                return HttpResponse(
                    status_code=int(getattr(response, "status", 200)),
                    text=body.decode("utf-8", errors="replace"),
                    headers=_normalize_headers(getattr(response, "headers", None)),
                )
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read()
            except Exception:  # pragma: no cover - защита от битого тела
                body = b""
            return HttpResponse(
                status_code=int(exc.code),
                text=body.decode("utf-8", errors="replace"),
                headers=_normalize_headers(getattr(exc, "headers", None)),
            )


def default_transport(session: Any | None = None) -> Transport:
    """Выбирает транспорт: ``RequestsTransport`` если ``requests`` доступен, иначе ``UrllibTransport``.

    :param session: опциональная готовая ``requests.Session``.
    :returns: экземпляр транспорта.
    """
    try:
        import requests  # noqa: F401  (проверка доступности)

        return RequestsTransport(session=session)
    except ImportError:
        return UrllibTransport()


@functools.lru_cache(maxsize=1)
def _network_exceptions() -> tuple[type[BaseException], ...]:
    """Возвращает кортеж сетевых исключений, при которых имеет смысл ретрай.

    Результат кэшируется через :func:`functools.lru_cache`, чтобы импорт
    ``requests`` (если он установлен) выполнялся однократно, а не при каждом
    создании клиента/запросе.
    """
    exceptions: list[type[BaseException]] = [
        urllib.error.URLError,
        TimeoutError,
        ConnectionError,
    ]
    try:
        import requests

        exceptions.append(requests.RequestException)
    except ImportError:
        pass
    return tuple(exceptions)


# --------------------------------------------------------------------------- #
# Клиент
# --------------------------------------------------------------------------- #
class DeezerClient:
    """Клиент Deezer API с инъектируемым транспортом.

    .. note::
        Клиент **не потокобезопасен** — не хранит блокировок и рассчитан на
        последовательные вызовы из одного потока. Для параллельной работы
        создавайте отдельный экземпляр на каждый поток.

    :param base_url: базовый URL API (по умолчанию ``https://api.deezer.com``).
    :param session: готовая ``requests.Session``; ``None`` — создать собственную.
    :param timeout: таймаут одного запроса в секундах (должен быть ``> 0``).
    :param max_retries: максимальное число повторных попыток (``>= 0``).
    :param backoff: базовая пауза экспоненциального backoff в секундах (``>= 0``).
    :param delay: минимальная пауза между последовательными запросами в секундах
        (``>= 0``).
    :param transport: явный транспорт (приоритетнее ``session``); для тестов.
    :param _sleep: инъектируемая функция сна (для тестов без задержек).
    :param time_fn: инъектируемые монотонные часы (для проверки rate-limit).
    :raises ValueError: если параметры выходят за допустимые границы.
    """

    def __init__(
        self,
        base_url: str = "https://api.deezer.com",
        session: Any | None = None,
        timeout: float = 10.0,
        max_retries: int = 3,
        backoff: float = 0.5,
        delay: float = 0.2,
        transport: Transport | None = None,
        _sleep: Callable[[float], None] = time.sleep,
        time_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_retries < 0:
            raise ValueError("max_retries must be >= 0")
        if backoff < 0:
            raise ValueError("backoff must be >= 0")
        if delay < 0:
            raise ValueError("delay must be >= 0")
        if timeout <= 0:
            raise ValueError("timeout must be > 0")

        self.base_url = base_url.rstrip("/")
        self.session = session
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff = backoff
        self.delay = delay

        if transport is not None:
            self.transport: Transport = transport
        elif session is not None:
            self.transport = RequestsTransport(session=session)
        else:
            self.transport = default_transport()

        self._sleep = _sleep
        self._time_fn = time_fn
        self._last_request_at: float | None = None
        self._network_exceptions = _network_exceptions()

    # ------------------------------------------------------------------ #
    # Жизненный цикл
    # ------------------------------------------------------------------ #
    def close(self) -> None:
        """Закрывает нижележащий транспорт, если он поддерживает ``close()``.

        Вызывается безопасно: отсутствие метода ``close`` у транспорта
        (например, у фейкового в тестах или у :class:`UrllibTransport`) не
        является ошибкой, а исключения внутри ``close()`` транспорта
        подавляются — закрытие не должно ронять CLI в ``finally``.
        """
        close = getattr(self.transport, "close", None)
        if not callable(close):
            return
        try:
            close()
        except Exception:  # pragma: no cover - защита от падений в finally
            logger.debug("Ошибка при закрытии транспорта Deezer", exc_info=True)

    def __enter__(self) -> "DeezerClient":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()

    # ------------------------------------------------------------------ #
    # Публичный API
    # ------------------------------------------------------------------ #
    def search(self, query: str, limit: int = 10) -> list[Track]:
        """Ищет треки по строке запроса.

        Если Deezer вернул блок ``error`` (например, невалидный запрос),
        возвращается пустой список — поиск не должен ронять batch-обработку.
        Битые элементы внутри ``data`` (например, dict без валидного ``id``)
        пропускаются с debug-логом, не прерывая обработку остальных.

        :param query: поисковый запрос.
        :param limit: максимум результатов; клиппится в диапазон ``1..100``
            (ограничение публичного Deezer API).
        :returns: список найденных треков (возможно пустой).
        :raises DeezerError: при исчерпании ретраев, битом JSON/неожидаемом формате.
        :raises DeezerRateLimitError: если последний ответ был 429 после ретраев.
        """
        limit = max(1, min(limit, 100))
        url = f"{self.base_url}/search"
        params = {"q": query, "limit": limit}
        response = self._request(url, params)
        payload = self._parse_json(response)

        if isinstance(payload, dict) and payload.get("error"):
            return []

        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list):
            raise DeezerError("Неожидаемый формат ответа /search: отсутствует список 'data'")

        tracks: list[Track] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            try:
                tracks.append(self._to_track(item))
            except DeezerError as exc:
                logger.debug("Пропущен битый элемент в ответе /search: %s (%r)", exc, item)
        return tracks

    def get_track(self, track_id: int | str) -> Track:
        """Возвращает трек по идентификатору.

        :param track_id: идентификатор трека Deezer.
        :returns: нормализованный :class:`Track`.
        :raises DeezerError: при блоке ``error``, битом JSON/неожидаемом формате
            или исчерпании ретраев.
        :raises DeezerRateLimitError: если последний ответ был 429 после ретраев.
        """
        url = f"{self.base_url}/track/{track_id}"
        response = self._request(url, params=None)
        payload = self._parse_json(response)

        if not isinstance(payload, dict):
            raise DeezerError("Неожидаемый формат ответа /track")
        if payload.get("error"):
            raise DeezerError(f"Ошибка Deezer API: {payload.get('error')}")
        if "id" not in payload:
            raise DeezerError("Неожидаемый формат ответа /track: отсутствует 'id'")

        return self._to_track(payload)

    # ------------------------------------------------------------------ #
    # Внутренняя логика
    # ------------------------------------------------------------------ #
    def _to_track(self, item: dict[str, Any]) -> Track:
        """Конвертирует словарь ответа Deezer в :class:`Track`."""
        try:
            track_id = int(item["id"])
        except (KeyError, TypeError, ValueError) as exc:
            raise DeezerError("Некорректный трек в ответе Deezer: отсутствует/невалиден 'id'") from exc

        artist_raw = item.get("artist")
        artist = ""
        if isinstance(artist_raw, dict):
            artist = str(artist_raw.get("name") or "")
        elif isinstance(artist_raw, str):
            artist = artist_raw

        album_raw = item.get("album")
        album = album_raw.get("title") if isinstance(album_raw, dict) else None

        duration_raw = item.get("duration")
        try:
            duration = int(duration_raw) if duration_raw is not None else None
        except (TypeError, ValueError):
            duration = None

        link = self._normalize_link(item.get("link"), track_id)

        return Track(
            id=track_id,
            title=str(item.get("title") or ""),
            artist=artist,
            link=link,
            album=str(album) if album is not None else None,
            duration=duration,
        )

    @staticmethod
    def _normalize_link(link: Any, track_id: int) -> str:
        """Приводит ссылку на трек к каноническому виду по ``track_id``.

        Если ``link`` — строка с host ``deezer.com`` (в т.ч. с query/utm),
        возвращается ``https://www.deezer.com/track/<id>``. При отсутствии или
        невалидности ссылки канонический адрес конструируется по ``id``.
        """
        if isinstance(link, str) and link.strip():
            parsed = urllib.parse.urlparse(link.strip())
            host = (parsed.hostname or "").lower()
            if host == "deezer.com" or host.endswith(".deezer.com"):
                return f"https://www.deezer.com/track/{track_id}"
        return f"https://www.deezer.com/track/{track_id}"

    def _parse_json(self, response: HttpResponse) -> Any:
        """Парсит тело ответа как JSON; битый JSON → :class:`DeezerError`."""
        try:
            return json.loads(response.text)
        except (ValueError, TypeError) as exc:
            raise DeezerError("Невалидный JSON в ответе Deezer API") from exc

    def _respect_rate_limit(self) -> None:
        """Выдерживает паузу ``delay`` с момента последнего запроса."""
        if self._last_request_at is None or self.delay <= 0:
            return
        elapsed = self._time_fn() - self._last_request_at
        remaining = self.delay - elapsed
        if remaining > 0:
            self._sleep(remaining)

    @staticmethod
    def _parse_retry_after(headers: dict[str, str]) -> float | None:
        """Парсит ``Retry-After`` (в секундах); при неудаче — ``None``.

        Поддерживается только числовой формат (включая дробный, например
        ``"2.5"``). HTTP-date не поддерживается — для такого значения
        возвращается ``None``, и вызывающая сторона использует backoff.
        Значение клиппится сверху ``MAX_RETRY_AFTER`` (``60`` c), чтобы
        ``Retry-After`` не блокировал клиент на неограниченное время.
        """
        raw = headers.get("retry-after") if headers else None
        if raw is None:
            return None
        try:
            value = float(str(raw).strip())
        except (TypeError, ValueError):
            return None
        if value < 0:
            return None
        return min(value, MAX_RETRY_AFTER)

    def _headers(self) -> dict[str, str]:
        """Заголовки запроса (нейтральный User-Agent)."""
        return {"User-Agent": USER_AGENT, "Accept": "application/json"}

    def _is_retryable_status(self, status_code: int) -> bool:
        """Является ли HTTP-код ретраибельным (429 или транзиентный 5xx)."""
        return status_code in RETRYABLE_STATUS_CODES

    def _request(self, url: str, params: dict[str, Any] | None) -> HttpResponse:
        """Выполняет GET с ретраями и возвращает успешный ответ (2xx).

        :raises DeezerRateLimitError: ответ 429 после исчерпания ретраев.
        :raises DeezerError: ответ 4xx/5xx (после ретраев) или сетевая ошибка.
        """
        last_status: int | None = None

        for attempt in range(self.max_retries + 1):
            self._respect_rate_limit()

            try:
                response = self.transport.get(
                    url,
                    params=params,
                    timeout=self.timeout,
                    headers=self._headers(),
                )
            except self._network_exceptions as exc:
                if attempt >= self.max_retries:
                    raise DeezerError(f"Сетевая ошибка Deezer API: {exc}") from exc
                self._last_request_at = self._time_fn()
                self._sleep(self.backoff * (2**attempt))
                continue

            self._last_request_at = self._time_fn()
            last_status = response.status_code

            if 200 <= response.status_code < 300:
                return response

            if self._is_retryable_status(response.status_code):
                if attempt >= self.max_retries:
                    break
                retry_after = self._parse_retry_after(response.headers)
                pause = retry_after if retry_after is not None else self.backoff * (2**attempt)
                self._sleep(pause)
                continue

            # Не-ретраибельный код — сразу ошибка.
            raise DeezerError(
                f"Deezer API вернул HTTP {response.status_code}: {response.text[:200]}"
            )

        if last_status == 429:
            raise DeezerRateLimitError(
                f"Превышен лимит запросов Deezer API после {self.max_retries} ретраев"
            )
        raise DeezerError(
            f"Deezer API недоступен после {self.max_retries} ретраев "
            f"(последний статус: {last_status})"
        )
