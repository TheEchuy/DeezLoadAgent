"""Базовые тесты CLI DeezLoadAgent (DEEZ-001 / DEEZ-005).

Покрывают справку, версию, разбор аргументов и ключевое поведение
:func:`deezloadagent.cli.main`: коды возврата для пустого входа, отсутствующего
файла, неверного расширения и ошибок разбора (класс ``TestMainBehavior``).
Сквозной поток и подмена сети — в ``test_cli_flow.py``.
Все тесты работают офлайн и не обращаются к сети.
"""

from __future__ import annotations

import pytest

import deezloadagent
from deezloadagent.cli import build_parser, main


class TestHelp:
    """--help должен показывать ключевые флаги и завершаться с кодом 0."""

    def test_help_exits_with_zero(self):
        # Arrange
        parser = build_parser()

        # Act / Assert
        with pytest.raises(SystemExit) as excinfo:
            parser.parse_args(["--help"])
        assert excinfo.value.code == 0

    def test_help_contains_key_flags(self, capsys):
        # Arrange
        parser = build_parser()

        # Act
        with pytest.raises(SystemExit):
            parser.parse_args(["--help"])
        out = capsys.readouterr().out

        # Assert
        for flag in (
            "--input",
            "--output",
            "--order",
            "--threshold",
            "--delay",
            "--timeout",
            "--max-retries",
            "--cache",
            "--no-cache",
            "--limit",
            "--verbose",
            "--version",
        ):
            assert flag in out, f"флаг {flag!r} отсутствует в выводе --help"

    def test_main_help_returns_zero_via_system_exit(self, capsys):
        # Act / Assert
        with pytest.raises(SystemExit) as excinfo:
            main(["--help"])
        assert excinfo.value.code == 0
        assert "--input" in capsys.readouterr().out


class TestVersion:
    """--version должен печатать текущую версию пакета."""

    def test_version_prints_expected_version(self, capsys):
        # Act / Assert
        with pytest.raises(SystemExit) as excinfo:
            main(["--version"])
        assert excinfo.value.code == 0

        out = capsys.readouterr().out
        assert deezloadagent.__version__ in out
        assert "deezloadagent" in out


class TestArgumentParsing:
    """Разбор аргументов отдаёт ожидаемые значения по умолчанию и явные."""

    def test_order_auto(self):
        # Arrange / Act
        args = build_parser().parse_args(["--order", "auto"])

        # Assert
        assert args.order == "auto"

    def test_order_default_is_auto(self):
        # Act
        args = build_parser().parse_args([])

        # Assert
        assert args.order == "auto"

    def test_threshold_float_parsed(self):
        # Arrange / Act
        args = build_parser().parse_args(["--threshold", "0.7"])

        # Assert
        assert args.threshold == pytest.approx(0.7)
        assert isinstance(args.threshold, float)

    def test_no_cache_disables_cache(self):
        # Arrange / Act
        args = build_parser().parse_args(["--no-cache"])

        # Assert
        assert args.cache is False

    def test_cache_enabled_by_default(self):
        # Act
        args = build_parser().parse_args([])

        # Assert
        assert args.cache is True

    def test_combined_flags(self):
        # Act
        args = build_parser().parse_args(
            ["--order", "auto", "--threshold", "0.7", "--no-cache"]
        )

        # Assert
        assert args.order == "auto"
        assert args.threshold == pytest.approx(0.7)
        assert args.cache is False

    def test_invalid_order_choice_rejected(self):
        # Act / Assert
        with pytest.raises(SystemExit) as excinfo:
            build_parser().parse_args(["--order", "unknown"])
        assert excinfo.value.code == 2


class TestMainBehavior:
    """main реализует реальную обработку и корректные коды возврата (офлайн)."""

    def test_main_without_input_returns_two(self, capsys):
        # Act
        result = main([])
        captured = capsys.readouterr()

        # Assert
        assert result == 2
        assert "--input" in captured.err

    def test_main_missing_file_returns_two(self, tmp_path, capsys):
        # Arrange
        missing = tmp_path / "missing.txt"

        # Act
        result = main(["--input", str(missing)])
        captured = capsys.readouterr()

        # Assert
        assert result == 2
        assert "не удалось прочитать" in captured.err

    def test_main_empty_input_writes_results_and_returns_zero(self, tmp_path):
        # Arrange — только комментарии/пустые строки: сеть не задействуется
        input_path = tmp_path / "tracks.txt"
        input_path.write_text("# только комментарий\n\n", encoding="utf-8")
        output_path = tmp_path / "out.csv"

        # Act
        result = main(
            ["--input", str(input_path), "--output", str(output_path), "--no-cache"]
        )

        # Assert
        assert result == 0
        assert output_path.exists()

    def test_main_invalid_output_extension_returns_two(self, tmp_path, capsys):
        # Arrange
        input_path = tmp_path / "tracks.txt"
        input_path.write_text("# пусто\n", encoding="utf-8")
        output_path = tmp_path / "out.xml"

        # Act
        result = main(
            ["--input", str(input_path), "--output", str(output_path), "--no-cache"]
        )
        captured = capsys.readouterr()

        # Assert
        assert result == 2
        assert "csv" in captured.err.lower() or "расширение" in captured.err.lower()

    def test_main_parse_errors_return_one(self, tmp_path, capsys):
        # Arrange — строка без разделителя порождает ошибку разбора
        input_path = tmp_path / "tracks.txt"
        input_path.write_text("НетРазделителяЗдесь\n", encoding="utf-8")
        output_path = tmp_path / "out.csv"

        # Act
        result = main(
            ["--input", str(input_path), "--output", str(output_path), "--no-cache"]
        )

        # Assert
        assert result == 1
        assert output_path.exists()
