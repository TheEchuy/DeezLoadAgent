"""Сквозные тесты CLI-потока DeezLoadAgent (DEEZ-005).

Проверяют полный офлайн-поток :func:`deezloadagent.cli.main`: разбор
аргументов, чтение входа (файл/stdin/BOM), обработку через
:func:`deezloadagent.pipeline.process`, запись CSV/TXT, сводку, коды
возврата и обработку прерывания.

Сеть не используется: ``DeezerClient`` и ``process`` подменяются через
``monkeypatch`` на уровне пространства имён ``deezloadagent.cli``.
Тесты оформлены по схеме AAA (Arrange-Act-Assert).
"""

from __future__ import annotations

import csv
import io
import logging
import sys

import pytest

import deezloadagent
from deezloadagent.cli import build_parser, main
from deezloadagent.deezer_client import DeezerError
from deezloadagent.pipeline import Result


# ---------------------------------------------------------------------------
# Вспомогательные средства
# ---------------------------------------------------------------------------


def make_result(
    status: str,
    *,
    input_: str = "Song - Artist",
    query_used: str = "Song Artist",
    found_title: str | None = None,
    found_artist: str | None = None,
    link: str | None = None,
    score: float = 0.0,
    error: str | None = None,
) -> Result:
    """Собирает :class:`Result` для подмены результата ``process``."""
    return Result(
        input=input_,
        query_used=query_used,
        found_title=found_title,
        found_artist=found_artist,
        link=link,
        status=status,
        score=score,
        error=error,
    )


class DummyClient:
    """Заглушка клиента Deezer: только запоминает аргументы конструктора."""

    def __init__(self, **kwargs: object) -> None:
        self.kwargs = kwargs

    def search(self, query: str, limit: int = 10) -> list:  # pragma: no cover
        raise AssertionError("Сеть не должна вызываться в тестах CLI")


def patch_process(
    monkeypatch: pytest.MonkeyPatch,
    results: list[Result] | None = None,
    *,
    side_effect: BaseException | None = None,
):
    """Патчит ``deezloadagent.cli.process`` фейком, пишущим вызовы.

    :param results: список результатов, который вернёт фейк.
    :param side_effect: исключение, которое фейк бросит вместо возврата.
    :returns: объект-рекордер с полями ``calls``, ``tracks``, ``kwargs``.
    """
    recorder = type("ProcessRecorder", (), {})()
    recorder.calls = 0
    recorder.tracks = []
    recorder.kwargs = {}

    def fake_process(tracks, client, cache, **kwargs):
        recorder.calls += 1
        recorder.tracks = list(tracks)
        recorder.kwargs = kwargs
        if side_effect is not None:
            raise side_effect
        return list(results or [])

    monkeypatch.setattr("deezloadagent.cli.process", fake_process)
    monkeypatch.setattr("deezloadagent.cli.DeezerClient", DummyClient)
    return recorder


# ---------------------------------------------------------------------------
# build_parser: dest/defaults/choices/actions
# ---------------------------------------------------------------------------


class TestBuildParserDetails:
    """Детальная проверка флагов парсера: dest, defaults, choices, aliases."""

    def test_defaults(self):
        # Arrange / Act
        args = build_parser().parse_args([])

        # Assert
        assert args.input is None
        assert args.output is None
        assert args.order == "auto"
        assert args.threshold == pytest.approx(0.72)
        assert args.delay == pytest.approx(0.2)
        assert args.timeout == pytest.approx(10.0)
        assert args.max_retries == 3
        assert args.limit == 10
        assert args.cache is True
        assert args.verbose is False

    def test_short_flags_map_to_dest(self):
        # Arrange / Act
        args = build_parser().parse_args(
            ["-i", "in.txt", "-o", "out.csv", "-v"]
        )

        # Assert
        assert args.input == "in.txt"
        assert args.output == "out.csv"
        assert args.verbose is True

    def test_numeric_flags_types_and_values(self):
        # Arrange / Act
        args = build_parser().parse_args(
            [
                "--threshold", "0.5",
                "--delay", "1.5",
                "--timeout", "3",
                "--max-retries", "5",
                "--limit", "25",
            ]
        )

        # Assert
        assert isinstance(args.threshold, float) and args.threshold == pytest.approx(0.5)
        assert isinstance(args.delay, float) and args.delay == pytest.approx(1.5)
        assert isinstance(args.timeout, float) and args.timeout == pytest.approx(3.0)
        assert isinstance(args.max_retries, int) and args.max_retries == 5
        assert isinstance(args.limit, int) and args.limit == 25

    @pytest.mark.parametrize("order", ["composer-first", "artist-first", "auto"])
    def test_order_accepts_all_choices(self, order):
        # Arrange / Act
        args = build_parser().parse_args(["--order", order])

        # Assert
        assert args.order == order

    def test_cache_and_no_cache_share_dest_cache(self):
        # Arrange
        parser = build_parser()

        # Act
        enabled = parser.parse_args(["--cache"])
        disabled = parser.parse_args(["--no-cache"])

        # Assert
        assert enabled.cache is True
        assert disabled.cache is False

    def test_version_action_exits_zero(self, capsys):
        # Act / Assert
        with pytest.raises(SystemExit) as excinfo:
            build_parser().parse_args(["--version"])
        assert excinfo.value.code == 0
        assert deezloadagent.__version__ in capsys.readouterr().out


# ---------------------------------------------------------------------------
# main: успешный поток / запись CSV и TXT
# ---------------------------------------------------------------------------


class TestMainSuccessFlow:
    """Успешный поток main: разбор, обработка, запись и сводка."""

    def test_csv_success_flow_writes_header_and_rows(
        self, tmp_path, monkeypatch, capsys
    ):
        # Arrange
        input_path = tmp_path / "tracks.txt"
        input_path.write_text("Bohemian Rhapsody - Queen\n", encoding="utf-8")
        output_path = tmp_path / "out.csv"
        results = [
            make_result(
                "found",
                input_="Bohemian Rhapsody - Queen",
                query_used="Bohemian Rhapsody Queen",
                found_title="Bohemian Rhapsody",
                found_artist="Queen",
                link="https://www.deezer.com/track/1",
                score=0.99,
            )
        ]
        recorder = patch_process(monkeypatch, results)

        # Act
        code = main(
            ["--input", str(input_path), "--output", str(output_path), "--no-cache"]
        )
        out = capsys.readouterr().out

        # Assert
        assert code == 0
        assert recorder.calls == 1
        assert len(recorder.tracks) == 1
        assert output_path.exists()

        with open(output_path, "r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle))
        assert rows[0] == [
            "input",
            "query_used",
            "found_title",
            "found_artist",
            "link",
            "status",
            "score",
        ]
        assert rows[1][0] == "Bohemian Rhapsody - Queen"
        assert rows[1][3] == "Queen"
        assert rows[1][5] == "found"

        # Сводка содержит счётчики и путь результата
        assert "Всего строк" in out
        assert "Треков обработано" in out
        assert "найдено" in out
        assert "неоднозначно" in out
        assert "не найдено" in out
        assert "ошибок" in out
        assert "Ошибок разбора" in out
        assert "Пропущено строк" in out
        assert str(output_path) in out

    def test_summary_counts_reflect_results(self, tmp_path, monkeypatch, capsys):
        # Arrange
        input_path = tmp_path / "tracks.txt"
        input_path.write_text("A - B\nC - D\nE - F\n", encoding="utf-8")
        output_path = tmp_path / "out.csv"
        results = [
            make_result("found", input_="A - B"),
            make_result("ambiguous", input_="C - D"),
            make_result("not_found", input_="E - F"),
        ]
        patch_process(monkeypatch, results)

        # Act
        code = main(
            ["--input", str(input_path), "--output", str(output_path), "--no-cache"]
        )
        out = capsys.readouterr().out

        # Assert
        assert code == 0
        summary = {line.split(":", 1)[0].strip(): line.split(":", 1)[1].strip()
                   for line in out.splitlines() if ":" in line}
        assert summary["найдено"] == "1"
        assert summary["неоднозначно"] == "1"
        assert summary["не найдено"] == "1"

    def test_txt_output_is_human_readable(self, tmp_path, monkeypatch):
        # Arrange
        input_path = tmp_path / "tracks.txt"
        input_path.write_text("Song - Artist\n", encoding="utf-8")
        output_path = tmp_path / "out.txt"
        results = [
            make_result(
                "found",
                input_="Song - Artist",
                query_used="Song Artist",
                found_title="Song",
                found_artist="Artist",
                link="https://www.deezer.com/track/42",
                score=0.9,
            )
        ]
        patch_process(monkeypatch, results)

        # Act
        code = main(
            ["--input", str(input_path), "--output", str(output_path), "--no-cache"]
        )

        # Assert
        assert code == 0
        content = output_path.read_text(encoding="utf-8")
        assert "статус: найдено" in content
        assert "https://www.deezer.com/track/42" in content
        assert "совпадение:" in content

    def test_stdin_input_is_read_and_processed(self, tmp_path, monkeypatch):
        # Arrange
        output_path = tmp_path / "out.csv"
        monkeypatch.setattr(sys, "stdin", io.StringIO("Song - Artist\n"))
        recorder = patch_process(monkeypatch, [make_result("found")])

        # Act
        code = main(["--input", "-", "--output", str(output_path), "--no-cache"])

        # Assert
        assert code == 0
        assert recorder.calls == 1
        assert len(recorder.tracks) == 1
        assert output_path.exists()

    def test_utf8_bom_input_is_parsed(self, tmp_path, monkeypatch):
        # Arrange — файл с BOM в начале
        input_path = tmp_path / "tracks.txt"
        input_path.write_text("Song - Artist\n", encoding="utf-8-sig")
        output_path = tmp_path / "out.csv"
        recorder = patch_process(monkeypatch, [make_result("found")])

        # Act
        code = main(
            ["--input", str(input_path), "--output", str(output_path), "--no-cache"]
        )

        # Assert
        assert code == 0
        assert len(recorder.tracks) == 1
        # BOM не должен попасть в первую часть трека
        first_candidate = recorder.tracks[0].candidates[0]
        assert not first_candidate.title.startswith("\ufeff")
        assert first_candidate.title == "Song"

    def test_cyrillic_input_and_output(self, tmp_path, monkeypatch):
        # Arrange
        input_path = tmp_path / "tracks.txt"
        input_path.write_text("Кино - Группа крови\n", encoding="utf-8")
        csv_path = tmp_path / "out.csv"
        txt_path = tmp_path / "out.txt"
        results = [
            make_result(
                "found",
                input_="Кино - Группа крови",
                query_used="Кино Группа крови",
                found_title="Группа крови",
                found_artist="Кино",
                link="https://www.deezer.com/track/7",
                score=0.88,
            )
        ]
        patch_process(monkeypatch, results)

        # Act
        csv_code = main(
            ["--input", str(input_path), "--output", str(csv_path), "--no-cache"]
        )
        txt_code = main(
            ["--input", str(input_path), "--output", str(txt_path), "--no-cache"]
        )

        # Assert
        assert csv_code == 0
        assert txt_code == 0
        csv_text = csv_path.read_text(encoding="utf-8-sig")
        assert "Группа крови" in csv_text
        assert "Кино" in csv_text
        txt_text = txt_path.read_text(encoding="utf-8")
        assert "Группа крови" in txt_text
        assert "Кино" in txt_text


# ---------------------------------------------------------------------------
# main: ошибки аргументов, чтения, формата, разбора
# ---------------------------------------------------------------------------


class TestMainErrorPaths:
    """Коды возврата и сообщения об ошибках в main."""

    def test_invalid_output_extension_returns_two(self, tmp_path, monkeypatch, capsys):
        # Arrange
        input_path = tmp_path / "tracks.txt"
        input_path.write_text("", encoding="utf-8")
        output_path = tmp_path / "out.json"
        patch_process(monkeypatch, [])

        # Act
        code = main(
            ["--input", str(input_path), "--output", str(output_path), "--no-cache"]
        )
        err = capsys.readouterr().err

        # Assert
        assert code == 2
        assert "расширение" in err.lower() or "csv" in err.lower()

    def test_missing_input_file_returns_two(self, tmp_path, capsys):
        # Arrange
        missing = tmp_path / "nope.txt"
        output_path = tmp_path / "out.csv"

        # Act
        code = main(["--input", str(missing), "--output", str(output_path)])
        err = capsys.readouterr().err

        # Assert
        assert code == 2
        assert "не удалось прочитать" in err
        assert not output_path.exists()

    def test_parse_errors_return_one_but_valid_lines_processed(
        self, tmp_path, monkeypatch
    ):
        # Arrange — одна битая строка без разделителя + одна валидная
        input_path = tmp_path / "tracks.txt"
        input_path.write_text("НетРазделителя\nSong - Artist\n", encoding="utf-8")
        output_path = tmp_path / "out.csv"
        recorder = patch_process(monkeypatch, [make_result("found")])

        # Act
        code = main(
            ["--input", str(input_path), "--output", str(output_path), "--no-cache"]
        )

        # Assert
        assert code == 1
        # Валидная строка всё равно дошла до process
        assert len(recorder.tracks) == 1
        assert output_path.exists()

    def test_all_error_results_return_one(self, tmp_path, monkeypatch):
        # Arrange — все результаты со статусом error
        input_path = tmp_path / "tracks.txt"
        input_path.write_text("A - B\nC - D\n", encoding="utf-8")
        output_path = tmp_path / "out.csv"
        results = [
            make_result("error", input_="A - B", error="boom"),
            make_result("error", input_="C - D", error="boom"),
        ]
        patch_process(monkeypatch, results)

        # Act
        code = main(
            ["--input", str(input_path), "--output", str(output_path), "--no-cache"]
        )

        # Assert
        assert code == 1
        assert output_path.exists()

    def test_mixed_error_and_found_returns_zero(self, tmp_path, monkeypatch):
        # Arrange — не все ошибки: успех
        input_path = tmp_path / "tracks.txt"
        input_path.write_text("A - B\nC - D\n", encoding="utf-8")
        output_path = tmp_path / "out.csv"
        results = [
            make_result("error", input_="A - B", error="boom"),
            make_result("found", input_="C - D"),
        ]
        patch_process(monkeypatch, results)

        # Act
        code = main(
            ["--input", str(input_path), "--output", str(output_path), "--no-cache"]
        )

        # Assert
        assert code == 0

    def test_keyboard_interrupt_returns_130(self, tmp_path, monkeypatch, capsys):
        # Arrange
        input_path = tmp_path / "tracks.txt"
        input_path.write_text("A - B\n", encoding="utf-8")
        output_path = tmp_path / "out.csv"
        patch_process(monkeypatch, side_effect=KeyboardInterrupt())

        # Act
        code = main(
            ["--input", str(input_path), "--output", str(output_path), "--no-cache"]
        )
        err = capsys.readouterr().err

        # Assert
        assert code == 130
        assert "прервано" in err

    def test_deezer_fatal_error_returns_one(self, tmp_path, monkeypatch, capsys):
        # Arrange
        input_path = tmp_path / "tracks.txt"
        input_path.write_text("A - B\n", encoding="utf-8")
        output_path = tmp_path / "out.csv"
        patch_process(monkeypatch, side_effect=DeezerError("api down"))

        # Act
        code = main(
            ["--input", str(input_path), "--output", str(output_path), "--no-cache"]
        )
        err = capsys.readouterr().err

        # Assert
        assert code == 1
        assert "Deezer API" in err


# ---------------------------------------------------------------------------
# main: кэш и логирование
# ---------------------------------------------------------------------------


class TestMainCacheAndLogging:
    """Поведение --no-cache и --verbose."""

    def test_no_cache_builds_disabled_cache_and_writes_no_file(
        self, tmp_path, monkeypatch
    ):
        # Arrange
        input_path = tmp_path / "tracks.txt"
        input_path.write_text("A - B\n", encoding="utf-8")
        output_path = tmp_path / "out.csv"
        cache_path = tmp_path / ".deez_cache.json"
        monkeypatch.setattr("deezloadagent.cli.DEFAULT_CACHE_PATH", str(cache_path))

        captured = {}

        class SpyCache:
            def __init__(self, path=None, enabled=True):
                captured["path"] = path
                captured["enabled"] = enabled

            def save(self):
                if captured.get("enabled") and captured.get("path"):
                    # имитируем запись файла только для включённого кэша
                    with open(captured["path"], "w", encoding="utf-8") as handle:
                        handle.write("{}")

        monkeypatch.setattr("deezloadagent.cli.Cache", SpyCache)
        patch_process(monkeypatch, [make_result("found")])

        # Act
        code = main(
            ["--input", str(input_path), "--output", str(output_path), "--no-cache"]
        )

        # Assert
        assert code == 0
        assert captured["enabled"] is False
        assert captured["path"] is None
        assert not cache_path.exists()

    def test_cache_enabled_by_default(self, tmp_path, monkeypatch):
        # Arrange
        input_path = tmp_path / "tracks.txt"
        input_path.write_text("A - B\n", encoding="utf-8")
        output_path = tmp_path / "out.csv"
        monkeypatch.setattr(
            "deezloadagent.cli.DEFAULT_CACHE_PATH", str(tmp_path / ".deez_cache.json")
        )

        captured = {}

        class SpyCache:
            def __init__(self, path=None, enabled=True):
                captured["path"] = path
                captured["enabled"] = enabled

            def save(self):
                pass

        monkeypatch.setattr("deezloadagent.cli.Cache", SpyCache)
        patch_process(monkeypatch, [make_result("found")])

        # Act
        code = main(["--input", str(input_path), "--output", str(output_path)])

        # Assert
        assert code == 0
        assert captured["enabled"] is True
        assert captured["path"] is not None

    def test_verbose_enables_debug_logging(self, tmp_path, monkeypatch):
        # Arrange
        input_path = tmp_path / "tracks.txt"
        input_path.write_text("A - B\n", encoding="utf-8")
        output_path = tmp_path / "out.csv"
        patch_process(monkeypatch, [make_result("found")])
        root = logging.getLogger()

        # Act
        try:
            code = main(
                [
                    "--input", str(input_path),
                    "--output", str(output_path),
                    "--no-cache",
                    "--verbose",
                ]
            )

            # Assert
            assert code == 0
            assert root.level == logging.DEBUG
        finally:
            root.setLevel(logging.WARNING)

    def test_non_verbose_uses_info_level(self, tmp_path, monkeypatch):
        # Arrange
        input_path = tmp_path / "tracks.txt"
        input_path.write_text("A - B\n", encoding="utf-8")
        output_path = tmp_path / "out.csv"
        patch_process(monkeypatch, [make_result("found")])
        root = logging.getLogger()

        # Act
        try:
            code = main(
                ["--input", str(input_path), "--output", str(output_path), "--no-cache"]
            )

            # Assert
            assert code == 0
            assert root.level == logging.INFO
        finally:
            root.setLevel(logging.WARNING)


# ---------------------------------------------------------------------------
# main: справка/версия на уровне CLI
# ---------------------------------------------------------------------------


class TestMainMeta:
    """--help и --version завершают main через SystemExit(0)."""

    def test_main_version_prints_version_and_exits_zero(self, capsys):
        # Act / Assert
        with pytest.raises(SystemExit) as excinfo:
            main(["--version"])
        assert excinfo.value.code == 0
        out = capsys.readouterr().out
        assert deezloadagent.__version__ in out

    def test_main_help_exits_zero(self, capsys):
        # Act / Assert
        with pytest.raises(SystemExit) as excinfo:
            main(["--help"])
        assert excinfo.value.code == 0
        assert "--output" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# main: ресурсы освобождаются в finally (M1/M2), прерывание везде → 130 (m6)
# ---------------------------------------------------------------------------


class ClosingClient:
    """Фейковый клиент Deezer с флагом закрытия."""

    def __init__(self, **kwargs: object) -> None:
        self.kwargs = kwargs
        self.closed = False

    def close(self) -> None:
        self.closed = True

    def search(self, query: str, limit: int = 10) -> list:  # pragma: no cover
        raise AssertionError("Сеть не должна вызываться в тестах CLI")


def patch_process_and_client(
    monkeypatch: pytest.MonkeyPatch,
    results: list[Result] | None = None,
    *,
    side_effect: BaseException | None = None,
) -> ClosingClient:
    """Патчит ``process`` и ``DeezerClient``; возвращает клиент-фейк."""
    instance = ClosingClient()
    monkeypatch.setattr("deezloadagent.cli.DeezerClient", lambda **kw: instance)

    def fake_process(tracks, client, cache, **kwargs):
        if side_effect is not None:
            raise side_effect
        return list(results or [])

    monkeypatch.setattr("deezloadagent.cli.process", fake_process)
    return instance


class TestResourceCleanup:
    """cache.save() и client.close() вызываются в finally."""

    def test_cache_save_called_on_keyboard_interrupt(
        self, tmp_path, monkeypatch
    ):
        # Arrange
        input_path = tmp_path / "tracks.txt"
        input_path.write_text("A - B\n", encoding="utf-8")
        output_path = tmp_path / "out.csv"
        saved = {"called": 0}

        class SpyCache:
            def __init__(self, path=None, enabled=True):
                self.path = path
                self.enabled = enabled

            def save(self):
                saved["called"] += 1

        monkeypatch.setattr("deezloadagent.cli.Cache", SpyCache)
        patch_process(monkeypatch, side_effect=KeyboardInterrupt())

        # Act
        code = main(
            ["--input", str(input_path), "--output", str(output_path), "--no-cache"]
        )

        # Assert
        assert code == 130
        assert saved["called"] == 1

    def test_cache_save_called_on_fatal_deezer_error(
        self, tmp_path, monkeypatch
    ):
        # Arrange
        input_path = tmp_path / "tracks.txt"
        input_path.write_text("A - B\n", encoding="utf-8")
        output_path = tmp_path / "out.csv"
        saved = {"called": 0}

        class SpyCache:
            def __init__(self, path=None, enabled=True):
                self.path = path
                self.enabled = enabled

            def save(self):
                saved["called"] += 1

        monkeypatch.setattr("deezloadagent.cli.Cache", SpyCache)
        patch_process(monkeypatch, side_effect=DeezerError("api down"))

        # Act
        code = main(
            ["--input", str(input_path), "--output", str(output_path), "--no-cache"]
        )

        # Assert
        assert code == 1
        assert saved["called"] == 1

    def test_cache_saved_to_file_on_keyboard_interrupt(self, tmp_path, monkeypatch):
        # Arrange — реальный Cache, включённый, путь во временном каталоге
        input_path = tmp_path / "tracks.txt"
        input_path.write_text("A - B\n", encoding="utf-8")
        output_path = tmp_path / "out.csv"
        cache_path = tmp_path / ".deez_cache.json"
        monkeypatch.setattr("deezloadagent.cli.DEFAULT_CACHE_PATH", str(cache_path))
        patch_process(monkeypatch, side_effect=KeyboardInterrupt())

        # Act
        code = main(["--input", str(input_path), "--output", str(output_path)])

        # Assert
        assert code == 130
        assert cache_path.exists()

    def test_client_closed_on_success(self, tmp_path, monkeypatch):
        # Arrange
        input_path = tmp_path / "tracks.txt"
        input_path.write_text("A - B\n", encoding="utf-8")
        output_path = tmp_path / "out.csv"
        client = patch_process_and_client(monkeypatch, [make_result("found")])

        # Act
        code = main(
            ["--input", str(input_path), "--output", str(output_path), "--no-cache"]
        )

        # Assert
        assert code == 0
        assert client.closed is True

    def test_client_closed_on_keyboard_interrupt(self, tmp_path, monkeypatch):
        # Arrange
        input_path = tmp_path / "tracks.txt"
        input_path.write_text("A - B\n", encoding="utf-8")
        output_path = tmp_path / "out.csv"
        client = patch_process_and_client(
            monkeypatch, side_effect=KeyboardInterrupt()
        )

        # Act
        code = main(
            ["--input", str(input_path), "--output", str(output_path), "--no-cache"]
        )

        # Assert
        assert code == 130
        assert client.closed is True

    def test_client_closed_on_fatal_deezer_error(self, tmp_path, monkeypatch):
        # Arrange
        input_path = tmp_path / "tracks.txt"
        input_path.write_text("A - B\n", encoding="utf-8")
        output_path = tmp_path / "out.csv"
        client = patch_process_and_client(
            monkeypatch, side_effect=DeezerError("api down")
        )

        # Act
        code = main(
            ["--input", str(input_path), "--output", str(output_path), "--no-cache"]
        )

        # Assert
        assert code == 1
        assert client.closed is True

    def test_keyboard_interrupt_in_read_input_returns_130(
        self, tmp_path, monkeypatch, capsys
    ):
        # Arrange
        output_path = tmp_path / "out.csv"
        monkeypatch.setattr(
            "deezloadagent.cli._read_input",
            lambda path: (_ for _ in ()).throw(KeyboardInterrupt()),
        )

        # Act
        code = main(["--input", "does-not-matter.txt", "--output", str(output_path)])
        err = capsys.readouterr().err

        # Assert
        assert code == 130
        assert "прервано" in err

    def test_keyboard_interrupt_in_write_results_returns_130_and_cleans_up(
        self, tmp_path, monkeypatch
    ):
        # Arrange — прерывание на этапе записи: finally всё равно закрывает
        input_path = tmp_path / "tracks.txt"
        input_path.write_text("A - B\n", encoding="utf-8")
        output_path = tmp_path / "out.csv"
        client = patch_process_and_client(monkeypatch, [make_result("found")])
        monkeypatch.setattr(
            "deezloadagent.cli.write_results",
            lambda results, path: (_ for _ in ()).throw(KeyboardInterrupt()),
        )
        saved = {"called": 0}

        class SpyCache:
            def __init__(self, path=None, enabled=True):
                self.path = path
                self.enabled = enabled

            def save(self):
                saved["called"] += 1

        monkeypatch.setattr("deezloadagent.cli.Cache", SpyCache)

        # Act
        code = main(
            ["--input", str(input_path), "--output", str(output_path), "--no-cache"]
        )

        # Assert
        assert code == 130
        assert saved["called"] == 1
        assert client.closed is True


class TestCacheSaveDisabled:
    """Cache.save() при enabled=False/path=None — no-op без файла."""

    def test_disabled_cache_save_creates_no_file(self, tmp_path):
        # Arrange
        from deezloadagent.pipeline import Cache

        cache_path = tmp_path / ".deez_cache.json"
        cache = Cache(path=str(cache_path), enabled=False)

        # Act
        cache.save()

        # Assert
        assert not cache_path.exists()

    def test_cache_without_path_save_is_noop(self):
        # Arrange
        from deezloadagent.pipeline import Cache

        cache = Cache(path=None, enabled=True)

        # Act (не должно бросать)
        cache.save()
