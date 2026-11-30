"""Батч-обработка списка треков, JSON-кэш и формирование результатов.

Модуль связывает вместе парсер (:class:`~deezloadagent.parser.ParsedTrack`),
HTTP-клиент Deezer и скоринг (:mod:`deezloadagent.matcher`): для каждой
входной строки выполняет поиск (с кэшем и fallback между порядками полей),
выбирает лучшего кандидата и формирует :class:`Result`.

Запись результатов в TXT/CSV вынесена в :mod:`deezloadagent.writers`.

Публичный API:

* :class:`Result` — результат обработки одной строки;
* :class:`Cache` — локальный JSON-кэш запросов Deezer;
* :func:`process` — батч-обработка списка треков.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from typing import Any, Iterable

from deezloadagent.deezer_client import DeezerError, DeezerRateLimitError, Track
from deezloadagent.matcher import best_match, normalize
from deezloadagent.parser import ParsedTrack

__all__ = [
    "Result",
    "Cache",
    "process",
]


@dataclass
class Result:
    """Результат обработки одной строки входа.

    :param input: исходная строка трека.
    :param query_used: поисковый запрос, фактически использованный в Deezer.
    :param found_title: найденное название композиции.
    :param found_artist: найденный исполнитель.
    :param link: ссылка на найденный трек Deezer.
    :param status: статус (``found`` / ``not_found`` / ``ambiguous`` / ``error``).
    :param score: оценка совпадения в диапазоне ``[0.0, 1.0]``.
    :param error: текст ошибки для ``status == "error"`` (иначе ``None``).
    """

    input: str
    query_used: str
    found_title: str | None
    found_artist: str | None
    link: str | None
    status: str
    score: float
    error: str | None = None


def _track_to_dict(track: Track) -> dict[str, Any]:
    """Сериализует :class:`Track` в JSON-совместимый словарь.

    :param track: трек Deezer.
    :returns: словарь с полями трека.
    """
    return {
        "id": track.id,
        "title": track.title,
        "artist": track.artist,
        "link": track.link,
        "album": track.album,
        "duration": track.duration,
    }


def _dict_to_track(data: dict[str, Any]) -> Track:
    """Восстанавливает :class:`Track` из словаря кэша.

    :param data: словарь с полями трека.
    :returns: экземпляр :class:`Track`.
    :raises KeyError: если отсутствует обязательное поле.
    :raises TypeError: если тип ``id`` не приводится к ``int``.
    """
    return Track(
        id=int(data["id"]),
        title=str(data.get("title") or ""),
        artist=str(data.get("artist") or ""),
        link=str(data.get("link") or ""),
        album=data.get("album"),
        duration=data.get("duration"),
    )


class Cache:
    """Локальный JSON-кэш результатов поиска Deezer.

    Ключ — нормализованный запрос с ``limit``; значение — список найденных
    треков. Кэш загружается лениво при первом обращении к :meth:`get`/:meth:`set`
    и сохраняется методом :meth:`save` атомарно (временный файл + ``os.replace``).

    Битый или отсутствующий файл кэша не приводит к падению — используется
    пустой кэш.

    :param path: путь к JSON-файлу кэша; ``None`` — кэш только в памяти.
    :param enabled: если ``False`` — :meth:`get` всегда ``None``, а
        :meth:`set`/:meth:`save` — no-op.
    """

    def __init__(self, path: str | None = None, enabled: bool = True) -> None:
        self.path = path
        self.enabled = enabled
        self._store: dict[str, list[dict[str, Any]]] = {}
        self._loaded = False

    @staticmethod
    def make_key(query: str, limit: int) -> str:
        """Строит ключ кэша из запроса и лимита результатов.

        :param query: поисковый запрос.
        :param limit: лимит результатов Deezer.
        :returns: нормализованный ключ кэша.
        """
        return normalize(f"{query}|limit={limit}")

    def _ensure_loaded(self) -> None:
        """Лениво загружает кэш из файла один раз."""
        if self._loaded:
            return
        self._loaded = True
        self.load()

    def load(self) -> None:
        """Загружает кэш из файла.

        Отсутствие файла, битый JSON или неожидаемая структура → пустой кэш
        без исключений. При ``enabled=False`` ничего не делает.
        """
        if not self.enabled or not self.path:
            return
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
        except (OSError, ValueError):
            self._store = {}
            return
        if not isinstance(payload, dict):
            self._store = {}
            return
        store: dict[str, list[dict[str, Any]]] = {}
        for key, value in payload.items():
            if isinstance(value, list):
                store[str(key)] = [item for item in value if isinstance(item, dict)]
        self._store = store

    def get(self, key: str) -> list[Track] | None:
        """Возвращает закэшированные треки по ключу.

        :param key: ключ кэша (см. :meth:`make_key`).
        :returns: список треков или ``None``, если ключа нет либо кэш отключён.
        """
        if not self.enabled:
            return None
        self._ensure_loaded()
        raw = self._store.get(key)
        if raw is None:
            return None
        tracks: list[Track] = []
        for item in raw:
            try:
                tracks.append(_dict_to_track(item))
            except (KeyError, TypeError, ValueError):
                continue
        return tracks

    def set(self, key: str, tracks: list[Track]) -> None:
        """Сохраняет треки в кэш под указанным ключом (без записи на диск).

        :param key: ключ кэша (см. :meth:`make_key`).
        :param tracks: список найденных треков.
        """
        if not self.enabled:
            return
        self._ensure_loaded()
        self._store[key] = [_track_to_dict(track) for track in tracks]

    def save(self) -> None:
        """Атомарно сохраняет кэш в файл.

        Запись выполняется во временный файл рядом с целевым с последующим
        ``os.replace``. При ``enabled=False`` или отсутствии пути — no-op.
        """
        if not self.enabled or not self.path:
            return
        temp_path = f"{self.path}.tmp"
        try:
            with open(temp_path, "w", encoding="utf-8") as handle:
                json.dump(self._store, handle, ensure_ascii=False, indent=2)
            os.replace(temp_path, self.path)
        except OSError as exc:  # pragma: no cover - защита от проблем с ФС
            logging.getLogger(__name__).warning("Не удалось сохранить кэш %s: %s", self.path, exc)
            try:
                if os.path.exists(temp_path):
                    os.remove(temp_path)
            except OSError:
                pass


def _build_query(title: str, artist: str) -> str:
    """Формирует поисковый запрос из названия и исполнителя.

    :param title: название композиции.
    :param artist: имя исполнителя.
    :returns: строка запроса ``"<title> <artist>"``.
    """
    return f"{title} {artist}".strip()


def _search(
    query: str,
    client: Any,
    cache: Cache,
    limit: int,
) -> list[Track]:
    """Выполняет поиск с использованием кэша.

    Сначала проверяется кэш; при промахе вызывается ``client.search``, а
    результат сохраняется в кэш.

    :param query: поисковый запрос.
    :param client: клиент Deezer с методом ``search(query, limit=...)``.
    :param cache: кэш запросов.
    :param limit: лимит результатов.
    :returns: список найденных треков.
    :raises DeezerError: при сетевой/API-ошибке клиента.
    :raises DeezerRateLimitError: при исчерпании лимита запросов.
    """
    key = Cache.make_key(query, limit)
    cached = cache.get(key)
    if cached is not None:
        return cached
    tracks = client.search(query, limit=limit)
    cache.set(key, tracks)
    return tracks


def _process_track(
    track: ParsedTrack,
    client: Any,
    cache: Cache,
    threshold: float,
    limit: int,
    logger: logging.Logger,
) -> Result:
    """Обрабатывает один :class:`ParsedTrack` с fallback между порядками.

    Кандидаты перебираются по порядку; поиск и скоринг выполняются до первого
    результата со статусом ``found``/``ambiguous`` — дальнейшие порядки (fallback)
    не запрашиваются. Сетевая ошибка по строке превращается в :class:`Result`
    со ``status="error"``. Если ни один порядок не дал совпадения — ``not_found``
    с первым использованным запросом.

    :param track: разобранная входная строка.
    :param client: клиент Deezer.
    :param cache: кэш запросов.
    :param threshold: порог признания совпадения.
    :param limit: лимит результатов поиска.
    :param logger: логгер для диагностических сообщений.
    :returns: :class:`Result` по строке.
    """
    first_query = ""

    for index, candidate in enumerate(track.candidates):
        query = _build_query(candidate.title, candidate.artist)
        if index == 0:
            first_query = query

        try:
            candidates_found = _search(query, client, cache, limit)
        except (DeezerRateLimitError, DeezerError) as exc:
            logger.warning("Ошибка поиска по %r: %s", query, exc)
            return Result(
                input=track.raw,
                query_used=query,
                found_title=None,
                found_artist=None,
                link=None,
                status="error",
                score=0.0,
                error=str(exc),
            )

        match = best_match(
            candidate.title, candidate.artist, candidates_found, threshold=threshold
        )
        if match.status in ("found", "ambiguous") and match.track is not None:
            return Result(
                input=track.raw,
                query_used=query,
                found_title=match.track.title,
                found_artist=match.track.artist,
                link=match.track.link,
                status=match.status,
                score=match.score,
            )

    return Result(
        input=track.raw,
        query_used=first_query,
        found_title=None,
        found_artist=None,
        link=None,
        status="not_found",
        score=0.0,
    )


def process(
    tracks: Iterable[ParsedTrack],
    client: Any,
    cache: Cache,
    *,
    threshold: float = 0.72,
    limit: int = 10,
    order: str = "auto",
    logger: logging.Logger | None = None,
) -> list[Result]:
    """Обрабатывает последовательность треков и возвращает результаты.

    Для каждой строки перебираются кандидаты порядка (для ``auto`` — оба,
    с fallback при ``not_found``), выполняется поиск через кэш/клиент и
    выбирается лучший результат. Сетевые ошибки не прерывают батч — по строке
    возвращается :class:`Result` со ``status="error"``.

    :param tracks: итерируемая последовательность разобранных треков
        (например ``parse_lines(...).tracks``).
    :param client: клиент Deezer с методом ``search(query, limit=...)``.
    :param cache: кэш запросов (см. :class:`Cache`).
    :param threshold: порог признания совпадения (``0.0..1.0``).
    :param limit: лимит результатов поиска на запрос.
    :param order: режим порядка полей (``composer-first``/``artist-first``/``auto``).
        Влияет на набор кандидатов, подготовленный парсером (``auto`` уже
        содержит оба порядка); сохраняется в сигнатуре для совместимости API.
    :param logger: опциональный логгер; по умолчанию — модульный.
    :returns: список :class:`Result` в порядке входа.
    """
    active_logger = logger or logging.getLogger(__name__)
    results: list[Result] = []
    for track in tracks:
        results.append(
            _process_track(
                track,
                client,
                cache,
                threshold,
                limit,
                active_logger,
            )
        )
    return results
