"""Тесты HTTP-клиента Deezer API (DEEZ-003).

Покрывают поиск и получение трека, нормализацию ответа в :class:`Track`,
ретраи на 429/5xx/сетевые ошибки, экспоненциальный backoff и учёт
``Retry-After``, rate-limit паузу, обработку битого JSON и публичный API.

Все тесты офлайн: сеть подменяется :class:`FakeTransport`, а ``_sleep`` и
``time_fn`` инъектируются, поэтому реальные задержки и запросы отсутствуют.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

import pytest

from deezloadagent import deezer_client
from deezloadagent.deezer_client import (
    USER_AGENT,
    DeezerClient,
    DeezerError,
    DeezerRateLimitError,
    HttpResponse,
    Track,
    Transport,
    default_transport,
)


# ---------------------------------------------------------------------------
# Хелперы и фейковый транспорт
# ---------------------------------------------------------------------------


class FakeTransport:
    """Транспорт-заглушка: отдаёт заранее заданные ответы и пишет вызовы.

    ``responses`` — список :class:`HttpResponse` либо исключений. Исключение
    поднимается вместо возврата ответа (имитация сетевой ошибки).
    """

    def __init__(self, responses):
        self._responses = list(responses)
        self.calls: list[dict] = []

    def get(self, url, params=None, timeout=10.0, headers=None):
        self.calls.append(
            {"url": url, "params": params, "timeout": timeout, "headers": headers}
        )
        if not self._responses:
            raise AssertionError("FakeTransport: неожиданный лишний запрос")
        item = self._responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    @property
    def call_count(self) -> int:
        return len(self.calls)


def json_response(payload, status_code=200, headers=None):
    """Собирает :class:`HttpResponse` с JSON-телом."""
    return HttpResponse(
        status_code=status_code,
        text=json.dumps(payload),
        headers=headers or {},
    )


class SleepRecorder:
    """Фиксирует аргументы вызовов ``_sleep`` вместо реального сна."""

    def __init__(self):
        self.calls: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


class FakeClock:
    """Подставные монотонные часы: отдаёт значения из последовательности.

    После исчерпания списка повторяет последнее значение.
    """

    def __init__(self, values):
        self._values = list(values)
        self._index = 0

    def __call__(self) -> float:
        if self._index < len(self._values):
            value = self._values[self._index]
            self._index += 1
            return value
        return self._values[-1] if self._values else 0.0


def make_client(transport, *, max_retries=3, backoff=0.5, delay=0.0, sleep=None, time_fn=None):
    """Создаёт клиент с фейковым транспортом и без реальных задержек."""
    return DeezerClient(
        base_url="https://api.deezer.com",
        transport=transport,
        timeout=5.0,
        max_retries=max_retries,
        backoff=backoff,
        delay=delay,
        _sleep=sleep if sleep is not None else SleepRecorder(),
        time_fn=time_fn if time_fn is not None else FakeClock([0.0]),
    )


SAMPLE_ITEM = {
    "id": 3135556,
    "title": "Harder, Better, Faster, Stronger",
    "artist": {"id": 27, "name": "Daft Punk"},
    "album": {"id": 302127, "title": "Discovery"},
    "duration": 224,
    "link": "https://www.deezer.com/track/3135556?utm_source=api",
}

CANONICAL_LINK = "https://www.deezer.com/track/3135556"


# ---------------------------------------------------------------------------
# 1-4. search
# ---------------------------------------------------------------------------


class TestSearch:
    """Поиск треков и нормализация результатов."""

    def test_valid_response_maps_fields_and_request(self):
        # Arrange
        transport = FakeTransport([json_response({"data": [SAMPLE_ITEM]})])
        client = make_client(transport)

        # Act
        tracks = client.search("daft punk", limit=5)

        # Assert — результат
        assert len(tracks) == 1
        track = tracks[0]
        assert isinstance(track, Track)
        assert track.id == 3135556
        assert track.title == "Harder, Better, Faster, Stronger"
        assert track.artist == "Daft Punk"
        assert track.album == "Discovery"
        assert track.duration == 224
        # Ссылка нормализована: query/utm отброшены.
        assert track.link == CANONICAL_LINK

        # Assert — запрос через транспорт
        assert transport.call_count == 1
        call = transport.calls[0]
        assert call["url"] == "https://api.deezer.com/search"
        assert call["params"] == {"q": "daft punk", "limit": 5}
        assert call["timeout"] == 5.0
        assert call["headers"]["User-Agent"] == USER_AGENT
        assert call["headers"]["Accept"] == "application/json"

    def test_missing_link_is_constructed_from_id(self):
        # Arrange
        item = {"id": 42, "title": "Song", "artist": {"name": "Artist"}}
        transport = FakeTransport([json_response({"data": [item]})])
        client = make_client(transport)

        # Act
        tracks = client.search("song")

        # Assert
        assert tracks[0].link == "https://www.deezer.com/track/42"

    def test_empty_data_returns_empty_list(self):
        # Arrange
        transport = FakeTransport([json_response({"data": []})])
        client = make_client(transport)

        # Act
        tracks = client.search("nothing")

        # Assert
        assert tracks == []

    def test_error_block_returns_empty_list(self):
        # Arrange
        transport = FakeTransport(
            [json_response({"error": {"type": "Exception", "message": "Invalid query"}})]
        )
        client = make_client(transport)

        # Act
        tracks = client.search("bad")

        # Assert
        assert tracks == []

    def test_non_dict_items_are_ignored(self):
        # Arrange
        transport = FakeTransport(
            [json_response({"data": [SAMPLE_ITEM, "garbage", 123, None]})]
        )
        client = make_client(transport)

        # Act
        tracks = client.search("mix")

        # Assert
        assert len(tracks) == 1
        assert tracks[0].id == 3135556

    def test_broken_item_without_valid_id_is_skipped(self):
        # Arrange: элемент без 'id' не должен ронять весь поиск.
        broken = {"title": "No id", "artist": {"name": "X"}}
        bad_type = {"id": "not-a-number", "title": "Bad"}
        transport = FakeTransport(
            [json_response({"data": [broken, bad_type, SAMPLE_ITEM]})]
        )
        client = make_client(transport)

        # Act
        tracks = client.search("mix")

        # Assert
        assert len(tracks) == 1
        assert tracks[0].id == 3135556

    def test_link_with_query_is_normalized(self):
        # Arrange
        item = {
            "id": 42,
            "title": "Song",
            "link": "https://www.deezer.com/track/42?utm_campaign=x&foo=bar",
        }
        transport = FakeTransport([json_response({"data": [item]})])
        client = make_client(transport)

        # Act
        tracks = client.search("song")

        # Assert
        assert tracks[0].link == "https://www.deezer.com/track/42"

    def test_limit_is_clipped_to_range(self):
        # Arrange
        transport = FakeTransport(
            [json_response({"data": []}), json_response({"data": []})]
        )
        client = make_client(transport)

        # Act
        client.search("q", limit=0)
        client.search("q", limit=999)

        # Assert
        assert transport.calls[0]["params"]["limit"] == 1
        assert transport.calls[1]["params"]["limit"] == 100


# ---------------------------------------------------------------------------
# 5-7. Ретраи
# ---------------------------------------------------------------------------


class TestRetries:
    """Повторы на 429/5xx, backoff и ``Retry-After``."""

    def test_429_then_429_then_200_uses_retry_after(self):
        # Arrange
        transport = FakeTransport(
            [
                json_response({"error": "slow down"}, status_code=429, headers={"retry-after": "2"}),
                json_response({"error": "slow down"}, status_code=429, headers={"retry-after": "1"}),
                json_response({"data": [SAMPLE_ITEM]}),
            ]
        )
        sleep = SleepRecorder()
        client = make_client(transport, sleep=sleep, time_fn=FakeClock([0.0]))

        # Act
        tracks = client.search("daft punk")

        # Assert
        assert len(tracks) == 1
        assert transport.call_count == 3
        # Retry-After учтён: 2.0 и 1.0 секунды соответственно.
        assert sleep.calls == [2.0, 1.0]

    def test_persistent_500_raises_deezer_error_after_retries(self):
        # Arrange
        transport = FakeTransport(
            [HttpResponse(500, "boom"), HttpResponse(500, "boom"), HttpResponse(500, "boom")]
        )
        sleep = SleepRecorder()
        client = make_client(transport, max_retries=2, backoff=0.5, sleep=sleep)

        # Act / Assert
        with pytest.raises(DeezerError):
            client.search("q")

        # max_retries=2 → 3 попытки; backoff 0.5*1 и 0.5*2.
        assert transport.call_count == 3
        assert sleep.calls == [0.5, 1.0]

    def test_persistent_429_raises_rate_limit_error(self):
        # Arrange
        transport = FakeTransport(
            [
                json_response({"error": "limited"}, status_code=429),
                json_response({"error": "limited"}, status_code=429),
                json_response({"error": "limited"}, status_code=429),
            ]
        )
        client = make_client(transport, max_retries=2, backoff=0.5)

        # Act / Assert
        with pytest.raises(DeezerRateLimitError):
            client.search("q")

        assert transport.call_count == 3

    def test_retry_after_invalid_falls_back_to_backoff(self):
        # Arrange
        transport = FakeTransport(
            [
                json_response({"error": "limited"}, status_code=429, headers={"retry-after": "soon"}),
                json_response({"data": []}),
            ]
        )
        sleep = SleepRecorder()
        client = make_client(transport, backoff=0.25, sleep=sleep)

        # Act
        tracks = client.search("q")

        # Assert
        assert tracks == []
        assert transport.call_count == 2
        assert sleep.calls == [0.25]

    def test_non_retryable_status_raises_immediately(self):
        # Arrange
        transport = FakeTransport([HttpResponse(404, "not found")])
        client = make_client(transport, max_retries=3)

        # Act / Assert
        with pytest.raises(DeezerError):
            client.search("q")

        # 404 не ретраится.
        assert transport.call_count == 1

    def test_retry_after_fractional_is_parsed(self):
        # Arrange: "2.5" должен парситься как 2.5 секунды.
        transport = FakeTransport(
            [
                json_response({"error": "limited"}, status_code=429, headers={"retry-after": "2.5"}),
                json_response({"data": []}),
            ]
        )
        sleep = SleepRecorder()
        client = make_client(transport, backoff=0.5, sleep=sleep)

        # Act
        tracks = client.search("q")

        # Assert
        assert tracks == []
        assert sleep.calls == [2.5]

    def test_retry_after_is_clipped_to_max(self):
        # Arrange: огромный Retry-After клиппится до MAX_RETRY_AFTER (60).
        transport = FakeTransport(
            [
                json_response({"error": "limited"}, status_code=429, headers={"retry-after": "3600"}),
                json_response({"data": []}),
            ]
        )
        sleep = SleepRecorder()
        client = make_client(transport, sleep=sleep)

        # Act
        client.search("q")

        # Assert
        assert sleep.calls == [deezer_client.MAX_RETRY_AFTER]

    def test_non_transient_5xx_is_not_retried(self):
        # Arrange: 501 не входит в транзиентные коды → сразу ошибка.
        transport = FakeTransport([HttpResponse(501, "not implemented")])
        client = make_client(transport, max_retries=3)

        # Act / Assert
        with pytest.raises(DeezerError):
            client.search("q")

        assert transport.call_count == 1


# ---------------------------------------------------------------------------
# 8-9. Битый JSON и сетевые исключения
# ---------------------------------------------------------------------------


class TestMalformedAndNetwork:
    """Обработка невалидного JSON и сетевых ошибок."""

    def test_invalid_json_raises_deezer_error(self):
        # Arrange
        transport = FakeTransport([HttpResponse(200, "{not valid json")])
        client = make_client(transport)

        # Act / Assert
        with pytest.raises(DeezerError):
            client.search("q")

        assert transport.call_count == 1

    @pytest.mark.parametrize("exc", [TimeoutError("timeout"), urllib.error.URLError("down")])
    def test_network_exception_then_success_retries(self, exc):
        # Arrange
        transport = FakeTransport([exc, json_response({"data": [SAMPLE_ITEM]})])
        sleep = SleepRecorder()
        client = make_client(transport, backoff=0.5, sleep=sleep)

        # Act
        tracks = client.search("q")

        # Assert
        assert len(tracks) == 1
        assert transport.call_count == 2
        assert sleep.calls == [0.5]

    def test_persistent_network_exception_raises_deezer_error(self):
        # Arrange
        transport = FakeTransport(
            [TimeoutError("t"), TimeoutError("t"), TimeoutError("t")]
        )
        client = make_client(transport, max_retries=2, backoff=0.1)

        # Act / Assert
        with pytest.raises(DeezerError):
            client.search("q")

        assert transport.call_count == 3


# ---------------------------------------------------------------------------
# 10. get_track
# ---------------------------------------------------------------------------


class TestGetTrack:
    """Получение трека по идентификатору."""

    def test_get_track_success_builds_url(self):
        # Arrange
        transport = FakeTransport([json_response(SAMPLE_ITEM)])
        client = make_client(transport)

        # Act
        track = client.get_track("7")

        # Assert
        assert isinstance(track, Track)
        assert track.id == SAMPLE_ITEM["id"]
        assert transport.call_count == 1
        assert transport.calls[0]["url"] == "https://api.deezer.com/track/7"
        assert transport.calls[0]["params"] is None

    def test_get_track_error_block_raises(self):
        # Arrange
        transport = FakeTransport(
            [json_response({"error": {"type": "DataException", "message": "no data"}})]
        )
        client = make_client(transport)

        # Act / Assert
        with pytest.raises(DeezerError):
            client.get_track(7)

    def test_get_track_non_dict_raises(self):
        # Arrange
        transport = FakeTransport([json_response([1, 2, 3])])
        client = make_client(transport)

        # Act / Assert
        with pytest.raises(DeezerError):
            client.get_track(7)

    def test_get_track_missing_id_raises(self):
        # Arrange
        transport = FakeTransport([json_response({"title": "no id"})])
        client = make_client(transport)

        # Act / Assert
        with pytest.raises(DeezerError):
            client.get_track(7)


# ---------------------------------------------------------------------------
# 11. Rate-limit пауза между запросами
# ---------------------------------------------------------------------------


class TestRateLimitPause:
    """Пауза ``delay`` с учётом времени, прошедшего с прошлого запроса."""

    def test_pause_uses_missing_remaining_time(self):
        # Arrange: delay=0.5; часы отдают 100.0 после 1-го запроса,
        # 100.1 при проверке перед 2-м → не хватает 0.4 c.
        transport = FakeTransport(
            [json_response({"data": []}), json_response({"data": []})]
        )
        sleep = SleepRecorder()
        clock = FakeClock([100.0, 100.1, 100.2])
        client = make_client(transport, delay=0.5, sleep=sleep, time_fn=clock)

        # Act
        client.search("first")
        client.search("second")

        # Assert
        assert transport.call_count == 2
        assert sleep.calls == [pytest.approx(0.4)]

    def test_no_pause_when_enough_time_elapsed(self):
        # Arrange: с прошлого запроса прошло больше delay → сна нет.
        transport = FakeTransport(
            [json_response({"data": []}), json_response({"data": []})]
        )
        sleep = SleepRecorder()
        clock = FakeClock([10.0, 20.0, 30.0])
        client = make_client(transport, delay=0.5, sleep=sleep, time_fn=clock)

        # Act
        client.search("first")
        client.search("second")

        # Assert
        assert sleep.calls == []


# ---------------------------------------------------------------------------
# 12-13. Транспорт по умолчанию и публичный API
# ---------------------------------------------------------------------------


class TestPublicApi:
    """``default_transport`` и экспортируемые символы."""

    def test_default_transport_implements_protocol(self):
        # Arrange / Act
        transport = default_transport()

        # Assert: объект реализует Transport, не падает без requests.
        assert isinstance(transport, Transport)
        assert hasattr(transport, "get")

    def test_default_transport_falls_back_to_urllib_without_requests(self, monkeypatch):
        # Arrange: имитируем отсутствие requests.
        import builtins

        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "requests":
                raise ImportError("requests not installed")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", fake_import)

        # Act
        transport = default_transport()

        # Assert
        assert isinstance(transport, deezer_client.UrllibTransport)

    def test_all_contains_public_symbols(self):
        # Arrange
        expected = {
            "Track",
            "DeezerClient",
            "DeezerError",
            "DeezerRateLimitError",
            "HttpResponse",
            "Transport",
            "RequestsTransport",
            "UrllibTransport",
            "default_transport",
        }

        # Act / Assert
        assert expected.issubset(set(deezer_client.__all__))

    def test_rate_limit_error_is_deezer_error_subclass(self):
        # Arrange / Act / Assert
        assert issubclass(DeezerRateLimitError, DeezerError)


# ---------------------------------------------------------------------------
# 14. UrllibTransport
# ---------------------------------------------------------------------------


class TestUrllibTransport:
    """``UrllibTransport.get`` при сетевых ошибках urllib."""

    def test_http_error_is_converted_to_response(self, monkeypatch):
        # Arrange: urllib.request.urlopen поднимает HTTPError.
        def fake_urlopen(request, timeout=None):
            raise urllib.error.HTTPError(
                request.full_url,
                503,
                "Service Unavailable",
                {"Retry-After": "5"},
                io_bytes(b'{"error": "down"}'),
            )

        monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
        transport = deezer_client.UrllibTransport()

        # Act
        response = transport.get("https://api.deezer.com/search", params={"q": "x"})

        # Assert
        assert response.status_code == 503
        assert response.text == '{"error": "down"}'
        assert response.headers.get("retry-after") == "5"


def io_bytes(data: bytes):
    """Оборачивает bytes в BytesIO для имитации тела ``HTTPError``."""
    import io

    return io.BytesIO(data)


# ---------------------------------------------------------------------------
# 15. Валидация параметров и жизненный цикл клиента
# ---------------------------------------------------------------------------


class TestValidationAndLifecycle:
    """Проверка валидации ``__init__`` и context manager транспорта."""

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"max_retries": -1},
            {"backoff": -0.1},
            {"delay": -0.1},
            {"timeout": 0},
            {"timeout": -1.0},
        ],
    )
    def test_invalid_parameters_raise_value_error(self, kwargs):
        # Arrange
        transport = FakeTransport([])

        # Act / Assert
        with pytest.raises(ValueError):
            DeezerClient(transport=transport, **kwargs)

    def test_requests_transport_context_manager_closes_owned_session(self):
        # Arrange
        class FakeSession:
            def __init__(self):
                self.closed = False

            def get(self, *args, **kwargs):  # pragma: no cover - не вызывается
                raise AssertionError("get не должен вызываться")

            def close(self):
                self.closed = True

        transport = deezer_client.RequestsTransport()
        transport._session = FakeSession()
        transport._owns_session = True

        # Act
        with transport as ctx:
            assert ctx is transport

        # Assert
        assert transport._session is None

    def test_requests_transport_does_not_close_foreign_session(self):
        # Arrange
        class FakeSession:
            def __init__(self):
                self.closed = False

            def close(self):
                self.closed = True

        session = FakeSession()
        transport = deezer_client.RequestsTransport(session=session)

        # Act
        transport.close()

        # Assert
        assert session.closed is False
