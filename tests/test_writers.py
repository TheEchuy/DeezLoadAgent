"""Тесты модуля записи результатов DeezLoadAgent (DEEZ-004).

Покрывают :func:`write_csv` (заголовок, BOM utf-8-sig, None → пусто,
кириллица), :func:`write_txt` (исходная строка, ссылка/причина, статус) и
:func:`write_results` (выбор формата по расширению, ``.json`` → ``ValueError``).

Все тесты офлайн — используется ``tmp_path``.
"""

from __future__ import annotations

import csv

import pytest

from deezloadagent.pipeline import Result
from deezloadagent.writers import CSV_FIELDS, write_csv, write_results, write_txt


def make_result(
    *,
    input_: str = "Song - Artist",
    query_used: str = "Song Artist",
    found_title: str | None = "Song",
    found_artist: str | None = "Artist",
    link: str | None = "https://www.deezer.com/track/1",
    status: str = "found",
    score: float = 1.0,
    error: str | None = None,
) -> Result:
    """Собирает :class:`Result` для тестов."""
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


# ---------------------------------------------------------------------------
# write_csv
# ---------------------------------------------------------------------------


class TestWriteCsv:
    """CSV-вывод: заголовок, кодировка, сериализация полей."""

    def test_creates_file_and_exact_header(self, tmp_path):
        # Arrange
        path = tmp_path / "out.csv"
        results = [make_result()]

        # Act
        write_csv(results, str(path))

        # Assert
        assert path.exists()
        with open(path, "r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle)
            header = next(reader)
        assert header == [
            "input",
            "query_used",
            "found_title",
            "found_artist",
            "link",
            "status",
            "score",
        ]
        assert tuple(header) == CSV_FIELDS

    def test_file_starts_with_utf8_bom(self, tmp_path):
        # Arrange
        path = tmp_path / "out.csv"
        write_csv([make_result()], str(path))

        # Act
        raw = path.read_bytes()

        # Assert
        assert raw.startswith(b"\xef\xbb\xbf")

    def test_row_matches_result(self, tmp_path):
        # Arrange
        path = tmp_path / "out.csv"
        result = make_result(
            input_="Song - Artist",
            query_used="Song Artist",
            found_title="Song",
            found_artist="Artist",
            link="https://www.deezer.com/track/1",
            status="found",
            score=0.9876,
        )

        # Act
        write_csv([result], str(path))

        # Assert
        with open(path, "r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        assert len(rows) == 1
        row = rows[0]
        assert row["input"] == "Song - Artist"
        assert row["query_used"] == "Song Artist"
        assert row["found_title"] == "Song"
        assert row["found_artist"] == "Artist"
        assert row["link"] == "https://www.deezer.com/track/1"
        assert row["status"] == "found"
        assert row["score"] == "0.9876"

    def test_none_values_become_empty_strings(self, tmp_path):
        # Arrange
        path = tmp_path / "out.csv"
        result = make_result(
            found_title=None,
            found_artist=None,
            link=None,
            status="not_found",
            score=0.0,
        )

        # Act
        write_csv([result], str(path))

        # Assert
        with open(path, "r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        row = rows[0]
        assert row["found_title"] == ""
        assert row["found_artist"] == ""
        assert row["link"] == ""

    def test_cyrillic_is_preserved(self, tmp_path):
        # Arrange
        path = tmp_path / "out.csv"
        result = make_result(
            input_="Группа крови - Кино",
            query_used="Группа крови Кино",
            found_title="Группа крови",
            found_artist="Кино",
        )

        # Act
        write_csv([result], str(path))

        # Assert
        with open(path, "r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        assert rows[0]["input"] == "Группа крови - Кино"
        assert rows[0]["found_title"] == "Группа крови"
        assert rows[0]["found_artist"] == "Кино"


# ---------------------------------------------------------------------------
# write_txt
# ---------------------------------------------------------------------------


class TestWriteTxt:
    """Человекочитаемый TXT-вывод."""

    def test_found_result_contains_input_link_status_and_match(self, tmp_path):
        # Arrange
        path = tmp_path / "out.txt"
        result = make_result(
            input_="Song - Artist",
            found_title="Song",
            found_artist="Artist",
            link="https://www.deezer.com/track/1",
            status="found",
        )

        # Act
        write_txt([result], str(path))
        content = path.read_text(encoding="utf-8")

        # Assert
        assert "Song - Artist" in content
        assert "https://www.deezer.com/track/1" in content
        assert "найдено" in content
        assert "Song — Artist" in content

    @pytest.mark.parametrize(
        ("status", "label"),
        [
            ("not_found", "не найдено"),
            ("ambiguous", "неоднозначно"),
            ("error", "ошибка"),
        ],
    )
    def test_status_labels(self, tmp_path, status, label):
        # Arrange
        path = tmp_path / "out.txt"
        result = make_result(
            status=status,
            error="boom" if status == "error" else None,
            link=None if status == "not_found" else "https://www.deezer.com/track/1",
        )

        # Act
        write_txt([result], str(path))
        content = path.read_text(encoding="utf-8")

        # Assert
        assert label in content
        assert "Song - Artist" in content

    def test_error_reason_included(self, tmp_path):
        # Arrange
        path = tmp_path / "out.txt"
        result = make_result(status="error", error="сетевая ошибка")

        # Act
        write_txt([result], str(path))
        content = path.read_text(encoding="utf-8")

        # Assert
        assert "сетевая ошибка" in content

    def test_file_is_utf8(self, tmp_path):
        # Arrange
        path = tmp_path / "out.txt"
        result = make_result(input_="Группа крови - Кино", found_title="Группа крови")

        # Act
        write_txt([result], str(path))

        # Assert: читается как utf-8 без ошибок.
        content = path.read_bytes().decode("utf-8")
        assert "Группа крови" in content


# ---------------------------------------------------------------------------
# write_results
# ---------------------------------------------------------------------------


class TestWriteResults:
    """Выбор формата записи по расширению файла."""

    def test_csv_extension_uses_csv_writer(self, tmp_path):
        # Arrange
        path = tmp_path / "out.csv"

        # Act
        write_results([make_result()], str(path))

        # Assert
        raw = path.read_bytes()
        assert path.exists()
        assert raw.startswith(b"\xef\xbb\xbf")

    def test_txt_extension_uses_txt_writer(self, tmp_path):
        # Arrange
        path = tmp_path / "out.txt"

        # Act
        write_results([make_result()], str(path))

        # Assert
        content = path.read_text(encoding="utf-8")
        assert "найдено" in content

    def test_uppercase_extension_is_accepted(self, tmp_path):
        # Arrange
        path = tmp_path / "out.TXT"

        # Act
        write_results([make_result()], str(path))

        # Assert
        assert path.exists()

    def test_json_extension_raises_value_error(self, tmp_path):
        # Arrange
        path = tmp_path / "out.json"

        # Act / Assert
        with pytest.raises(ValueError):
            write_results([make_result()], str(path))
