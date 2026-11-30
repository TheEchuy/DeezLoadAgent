"""Тесты батч-обработки, кэша и формирования результатов DeezLoadAgent (DEEZ-004).

Покрывают :class:`Cache` (round-trip, JSON, атомарность, битый файл,
``enabled=False``, сериализация :class:`Track`) и :func:`process` (fallback
между порядками, ошибки, неоднозначность, кэш, ``limit``).

Все тесты офлайн — используется ``FakeClient`` и ``tmp_path``.
"""

from __future__ import annotations

import json

import pytest

from deezloadagent.deezer_client import DeezerError, Track
from deezloadagent.parser import parse_line
from deezloadagent.pipeline import Cache, Result, process


# ---------------------------------------------------------------------------
# Вспомогательные средства
# ---------------------------------------------------------------------------


def make_track(
    title: str,
    artist: str,
    track_id: int = 1,
    link: str | None = None,
    album: str | None = None,
    duration: int | None = None,
) -> Track:
    """Собирает :class:`Track` для тестов."""
    return Track(
        id=track_id,
        title=title,
        artist=artist,
        link=link or f"https://www.deezer.com/track/{track_id}",
        album=album,
        duration=duration,
    )


class FakeClient:
    """Фейковый клиент Deezer: возвращает заданные ответы и пишет запросы.

    :param responses: отображение ``query -> list[Track] | Exception``.
    """

    def __init__(self, responses: dict[str, object] | None = None) -> None:
        self.responses = responses or {}
        self.queries: list[str] = []
        self.limits: list[int] = []
        self.calls = 0

    def search(self, query: str, limit: int = 10) -> list[Track]:
        self.calls += 1
        self.queries.append(query)
        self.limits.append(limit)
        response = self.responses.get(query, [])
        if isinstance(response, Exception):
            raise response
        return list(response)  # type: ignore[arg-type]


def parsed(raw: str, order: str = "auto"):
    """Разбирает строку через реальный парсер."""
    track = parse_line(raw, order=order)
    assert track is not None
    return track


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------


class TestCache:
    """Локальный JSON-кэш запросов Deezer."""

    def test_set_get_round_trip_in_memory(self):
        # Arrange
        cache = Cache()
        tracks = [make_track("Song", "Band", track_id=1)]
        key = Cache.make_key("Song Band", 10)

        # Act
        cache.set(key, tracks)
        result = cache.get(key)

        # Assert
        assert result is not None
        assert len(result) == 1
        assert result[0] == tracks[0]

    def test_get_missing_key_returns_none(self):
        # Arrange
        cache = Cache()

        # Act / Assert
        assert cache.get("no-such-key") is None

    def test_save_writes_valid_json_file(self, tmp_path):
        # Arrange
        path = tmp_path / "cache.json"
        cache = Cache(path=str(path))
        cache.set(Cache.make_key("Song Band", 10), [make_track("Song", "Band")])

        # Act
        cache.save()

        # Assert
        assert path.exists()
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        assert isinstance(payload, dict)
        assert len(payload) == 1

    def test_atomic_write_leaves_no_temp_file(self, tmp_path):
        # Arrange
        path = tmp_path / "cache.json"
        cache = Cache(path=str(path))
        cache.set("key", [make_track("Song", "Band")])

        # Act
        cache.save()

        # Assert: временный файл не остаётся, целевой — валидный JSON.
        assert not (tmp_path / "cache.json.tmp").exists()
        with open(path, "r", encoding="utf-8") as handle:
            json.load(handle)

    def test_load_round_trip_from_file(self, tmp_path):
        # Arrange
        path = tmp_path / "cache.json"
        key = Cache.make_key("Song Band", 10)
        writer = Cache(path=str(path))
        writer.set(key, [make_track("Song", "Band", track_id=42)])

        # Act
        writer.save()
        reader = Cache(path=str(path))
        result = reader.get(key)

        # Assert
        assert result is not None
        assert result[0].id == 42
        assert result[0].title == "Song"
        assert result[0].artist == "Band"

    def test_broken_json_does_not_crash(self, tmp_path):
        # Arrange
        path = tmp_path / "cache.json"
        path.write_text("{ this is not json", encoding="utf-8")
        cache = Cache(path=str(path))

        # Act / Assert: битый файл → пустой кэш, без исключений.
        assert cache.get("key") is None
        cache.set("key", [make_track("Song", "Band")])
        assert cache.get("key") is not None

    def test_missing_file_is_empty_cache(self, tmp_path):
        # Arrange
        cache = Cache(path=str(tmp_path / "absent.json"))

        # Act / Assert
        assert cache.get("key") is None

    def test_non_dict_payload_is_ignored(self, tmp_path):
        # Arrange
        path = tmp_path / "cache.json"
        path.write_text("[1, 2, 3]", encoding="utf-8")
        cache = Cache(path=str(path))

        # Act / Assert
        assert cache.get("key") is None

    def test_disabled_cache_get_returns_none(self):
        # Arrange
        cache = Cache(enabled=False)

        # Act
        cache.set("key", [make_track("Song", "Band")])

        # Assert
        assert cache.get("key") is None

    def test_disabled_cache_set_is_noop_and_save_creates_no_file(self, tmp_path):
        # Arrange
        path = tmp_path / "cache.json"
        cache = Cache(path=str(path), enabled=False)

        # Act
        cache.set("key", [make_track("Song", "Band")])
        cache.save()

        # Assert
        assert not path.exists()

    def test_track_serialization_preserves_all_fields(self, tmp_path):
        # Arrange
        path = tmp_path / "cache.json"
        key = Cache.make_key("Song Band", 5)
        track = make_track(
            "Song",
            "Band",
            track_id=99,
            link="https://www.deezer.com/track/99",
            album="Album X",
            duration=213,
        )
        writer = Cache(path=str(path))
        writer.set(key, [track])

        # Act
        writer.save()
        result = Cache(path=str(path)).get(key)

        # Assert
        assert result is not None
        stored = result[0]
        assert stored.id == 99
        assert stored.title == "Song"
        assert stored.artist == "Band"
        assert stored.link == "https://www.deezer.com/track/99"
        assert stored.album == "Album X"
        assert stored.duration == 213


# ---------------------------------------------------------------------------
# process — fallback между порядками
# ---------------------------------------------------------------------------


class TestProcessFallback:
    """Перебор порядков полей и статусы результата."""

    def test_first_order_found_makes_single_request(self):
        # Arrange: auto → (Song, Artist), (Artist, Song).
        client = FakeClient(
            {"Song Artist": [make_track("Song", "Artist", track_id=1)]}
        )
        track = parsed("Song - Artist")

        # Act
        results = process([track], client, Cache())

        # Assert
        assert client.calls == 1
        assert client.queries == ["Song Artist"]
        result = results[0]
        assert result.status == "found"
        assert result.query_used == "Song Artist"
        assert result.found_title == "Song"
        assert result.found_artist == "Artist"
        assert result.link == "https://www.deezer.com/track/1"

    def test_first_not_found_second_found_uses_two_requests(self):
        # Arrange: первый порядок даёт пусто, второй — совпадение.
        client = FakeClient(
            {"Artist Whatever": [make_track("Artist", "Whatever", track_id=2)]}
        )
        track = parsed("Whatever - Artist")

        # Act
        results = process([track], client, Cache())

        # Assert
        assert client.calls == 2
        assert client.queries == ["Whatever Artist", "Artist Whatever"]
        result = results[0]
        assert result.status == "found"
        assert result.query_used == "Artist Whatever"

    def test_both_not_found(self):
        # Arrange
        client = FakeClient({})
        track = parsed("Song - Artist")

        # Act
        results = process([track], client, Cache())

        # Assert
        assert client.calls == 2
        result = results[0]
        assert result.status == "not_found"
        assert result.found_title is None
        assert result.found_artist is None
        assert result.link is None
        assert result.query_used == "Song Artist"

    def test_ambiguous_status_is_propagated(self):
        # Arrange: два одинаковых кандидата → ambiguous.
        client = FakeClient(
            {
                "Song Artist": [
                    make_track("Song", "Artist", track_id=1),
                    make_track("Song", "Artist", track_id=2),
                ]
            }
        )
        track = parsed("Song - Artist")

        # Act
        results = process([track], client, Cache())

        # Assert
        assert client.calls == 1
        assert results[0].status == "ambiguous"
        assert results[0].found_title == "Song"


# ---------------------------------------------------------------------------
# process — ошибки и батч
# ---------------------------------------------------------------------------


class TestProcessErrors:
    """Сетевая ошибка по строке не прерывает батч."""

    def test_deezer_error_marks_row_and_continues_batch(self):
        # Arrange
        client = FakeClient(
            {
                "Bad Line": DeezerError("boom"),
                "Good Track": [make_track("Good", "Track", track_id=5)],
            }
        )
        tracks = [parsed("Bad - Line"), parsed("Good - Track")]

        # Act
        results = process(tracks, client, Cache())

        # Assert
        assert len(results) == 2
        error_result = results[0]
        assert error_result.status == "error"
        assert error_result.error == "boom"
        assert error_result.query_used == "Bad Line"
        # Вторая строка всё равно обработана.
        assert results[1].status == "found"
        assert results[1].found_title == "Good"


# ---------------------------------------------------------------------------
# process — кэш и limit
# ---------------------------------------------------------------------------


class TestProcessCacheAndLimit:
    """Взаимодействие с кэшем и проброс ``limit`` в клиент."""

    def test_second_run_from_saved_cache_hits_cache_without_client(self, tmp_path):
        # Arrange
        path = tmp_path / "cache.json"
        track = parsed("Song - Artist")

        first_client = FakeClient(
            {"Song Artist": [make_track("Song", "Artist", track_id=1)]}
        )
        first_cache = Cache(path=str(path))
        process([track], first_client, first_cache)
        first_cache.save()

        # Второй запуск: новый Cache из того же файла, новый счётчик клиента.
        second_client = FakeClient({})
        second_cache = Cache(path=str(path))

        # Act
        results = process([track], second_client, second_cache)

        # Assert
        assert second_client.calls == 0
        assert results[0].status == "found"
        assert results[0].found_title == "Song"

    def test_disabled_cache_still_calls_client(self, tmp_path):
        # Arrange
        path = tmp_path / "cache.json"
        track = parsed("Song - Artist")
        client = FakeClient(
            {"Song Artist": [make_track("Song", "Artist", track_id=1)]}
        )
        cache = Cache(path=str(path), enabled=False)

        # Act
        process([track], client, cache)
        process([track], client, cache)

        # Assert: кэш отключён → клиент вызывается на каждом запуске.
        assert client.calls == 2

    def test_limit_is_forwarded_to_client_search(self):
        # Arrange
        client = FakeClient(
            {"Song Artist": [make_track("Song", "Artist")]}
        )
        track = parsed("Song - Artist")

        # Act
        process([track], client, Cache(), limit=25)

        # Assert
        assert client.limits == [25]

    def test_multiple_tracks_preserve_order_and_count(self):
        # Arrange
        client = FakeClient(
            {
                "First Band": [make_track("First", "Band", track_id=1)],
                "Second Band": [make_track("Second", "Band", track_id=2)],
                "Third Band": [make_track("Third", "Band", track_id=3)],
            }
        )
        tracks = [
            parsed("First - Band"),
            parsed("Second - Band"),
            parsed("Third - Band"),
        ]

        # Act
        results = process(tracks, client, Cache())

        # Assert
        assert isinstance(results[0], Result)
        assert len(results) == len(tracks) == 3
        assert [r.found_title for r in results] == ["First", "Second", "Third"]
