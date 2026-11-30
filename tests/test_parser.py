"""Тесты модуля парсинга входных строк DeezLoadAgent (DEEZ-002).

Покрывают разбор разделителей, режимы порядка полей, нормализацию частей,
приоритет пробельного разделителя, обработку пустых строк/комментариев,
ошибки разбора и агрегированный результат :func:`parse_lines`.

Все тесты офлайн — сеть не используется.
"""

from __future__ import annotations

import pytest

from deezloadagent import parser
from deezloadagent.parser import (
    CandidateOrder,
    ParseError,
    ParsedTrack,
    ParseResult,
    parse_line,
    parse_lines,
)


# ---------------------------------------------------------------------------
# Разделители
# ---------------------------------------------------------------------------


class TestDelimiters:
    """Поддерживаемые разделители: ``-``, ``–``, ``—`` — с пробелами и без."""

    @pytest.mark.parametrize(
        ("raw", "left", "right"),
        [
            ("Song - Artist", "Song", "Artist"),
            ("Song – Artist", "Song", "Artist"),
            ("Song — Artist", "Song", "Artist"),
            ("Song-Artist", "Song", "Artist"),
            ("Song–Artist", "Song", "Artist"),
            ("Song—Artist", "Song", "Artist"),
        ],
    )
    def test_delimiter_variants_split_into_two_parts(self, raw, left, right):
        # Arrange / Act
        result = parse_line(raw, order="composer-first")

        # Assert
        assert result is not None
        assert result.candidates == (CandidateOrder(left, right),)


# ---------------------------------------------------------------------------
# Порядок полей
# ---------------------------------------------------------------------------


class TestOrder:
    """Режимы ``composer-first``, ``artist-first`` и ``auto``."""

    def test_composer_first_keeps_left_as_title(self):
        # Arrange / Act
        result = parse_line("Song - Artist", order="composer-first")

        # Assert
        assert result is not None
        assert result.candidates == (CandidateOrder(title="Song", artist="Artist"),)

    def test_artist_first_swaps_parts(self):
        # Arrange / Act
        result = parse_line("Artist - Song", order="artist-first")

        # Assert
        assert result is not None
        assert result.candidates == (CandidateOrder(title="Song", artist="Artist"),)

    def test_auto_returns_two_candidates_in_expected_order(self):
        # Arrange / Act
        result = parse_line("Song - Artist", order="auto")

        # Assert
        assert result is not None
        assert result.candidates == (
            CandidateOrder("Song", "Artist"),
            CandidateOrder("Artist", "Song"),
        )

    def test_auto_is_default_order(self):
        # Arrange / Act
        result = parse_line("Song - Artist")

        # Assert
        assert result is not None
        assert len(result.candidates) == 2
        assert result.candidates[0] == CandidateOrder("Song", "Artist")


# ---------------------------------------------------------------------------
# Нормализация
# ---------------------------------------------------------------------------


class TestNormalization:
    """Сжатие пробелов, снятие кавычек, сохранение исходной строки."""

    def test_collapses_internal_and_surrounding_whitespace(self):
        # Arrange
        raw = "  Song    Name  -   Artist   Name  "

        # Act
        result = parse_line(raw, order="composer-first")

        # Assert
        assert result is not None
        assert result.candidates == (
            CandidateOrder("Song Name", "Artist Name"),
        )

    @pytest.mark.parametrize(
        "raw",
        [
            '"Song" - "Artist"',
            "«Song» - «Artist»",
            "'Song' - 'Artist'",
            "“Song” - “Artist”",
        ],
    )
    def test_strips_surrounding_quotes(self, raw):
        # Arrange / Act
        result = parse_line(raw, order="composer-first")

        # Assert
        assert result is not None
        assert result.candidates == (CandidateOrder("Song", "Artist"),)

    def test_preserves_raw_source_line(self):
        # Arrange
        raw = '  "Song Name"  -  «Artist»  '

        # Act
        result = parse_line(raw, order="composer-first")

        # Assert
        assert result is not None
        assert result.raw == raw
        assert result.candidates[0] == CandidateOrder("Song Name", "Artist")


# ---------------------------------------------------------------------------
# Кавычки: части из одних кавычек и кавычки вокруг всей строки
# ---------------------------------------------------------------------------


class TestQuoteEdgeCases:
    """Граничные случаи нормализации кавычек."""

    @pytest.mark.parametrize("raw", ['" - Artist', "« - Artist"])
    def test_part_of_only_quotes_is_treated_as_empty(self, raw):
        # Arrange / Act / Assert
        with pytest.raises(ParseError) as excinfo:
            parse_line(raw, line_no=4)
        assert excinfo.value.line_no == 4
        assert excinfo.value.raw == raw
        assert "пуст" in excinfo.value.reason

    @pytest.mark.parametrize(
        "raw",
        [
            "«Song - Artist»",
            '"Song - Artist"',
            "«\"Song\"» - Artist",
        ],
    )
    def test_wrapping_quotes_stripped_before_split(self, raw):
        # Arrange / Act
        result = parse_line(raw, order="composer-first")

        # Assert
        assert result is not None
        assert result.candidates == (CandidateOrder("Song", "Artist"),)


# ---------------------------------------------------------------------------
# Приоритет пробельного разделителя
# ---------------------------------------------------------------------------


class TestDelimiterPriority:
    """Разделитель с пробелами важнее дефиса внутри слова."""

    def test_hyphenated_word_not_split_first(self):
        # Arrange
        raw = "Jay-Z - 99 Problems"

        # Act
        result = parse_line(raw, order="composer-first")

        # Assert
        assert result is not None
        assert result.candidates == (CandidateOrder("Jay-Z", "99 Problems"),)

    def test_multiple_spaced_delimiters_split_at_first(self):
        # Arrange
        raw = "A-B - C-D"

        # Act
        result = parse_line(raw, order="composer-first")

        # Assert
        assert result is not None
        assert result.candidates == (CandidateOrder("A-B", "C-D"),)

    def test_bare_delimiter_without_spaces_is_intentional(self):
        # Arrange: строка без пробелов вокруг дефиса намеренно трактуется
        # как две части (поддержка ввода без пробелов).
        raw = "A-B"

        # Act
        result = parse_line(raw, order="auto")

        # Assert
        assert result is not None
        assert result.candidates == (
            CandidateOrder("A", "B"),
            CandidateOrder("B", "A"),
        )


# ---------------------------------------------------------------------------
# Пустые строки и комментарии
# ---------------------------------------------------------------------------


class TestSkip:
    """Пустые строки и ``#``-комментарии возвращают ``None``."""

    @pytest.mark.parametrize("raw", ["", "   ", "\t", "# comment", "   # comment"])
    def test_returns_none_for_blank_or_comment(self, raw):
        # Arrange / Act
        result = parse_line(raw)

        # Assert
        assert result is None

    def test_parse_lines_counts_skipped(self):
        # Arrange
        lines = ["", "   ", "# comment", "Song - Artist"]

        # Act
        result = parse_lines(lines)

        # Assert
        assert result.skipped == 3
        assert len(result.tracks) == 1


# ---------------------------------------------------------------------------
# Ошибки разбора
# ---------------------------------------------------------------------------


class TestErrors:
    """Невалидные строки дают :class:`ParseError` с корректным контекстом."""

    def test_missing_delimiter_raises_parse_error(self):
        # Arrange
        raw = "Just a title"

        # Act / Assert
        with pytest.raises(ParseError) as excinfo:
            parse_line(raw, line_no=7)
        err = excinfo.value
        assert err.line_no == 7
        assert err.raw == raw
        assert err.reason  # непустая причина

    @pytest.mark.parametrize(
        "raw",
        ["Song - ", " - Artist", "Song -    ", "    - Artist"],
    )
    def test_empty_part_raises_parse_error(self, raw):
        # Arrange / Act / Assert
        with pytest.raises(ParseError) as excinfo:
            parse_line(raw, line_no=3)
        err = excinfo.value
        assert err.line_no == 3
        assert err.raw == raw
        assert "пуст" in err.reason


# ---------------------------------------------------------------------------
# parse_lines — агрегация
# ---------------------------------------------------------------------------


class TestParseLines:
    """Смешанный набор строк: треки, ошибки, пропуски, нумерация."""

    def test_mixed_input_aggregates_correctly(self):
        # Arrange
        lines = [
            "Song A - Artist A",  # 1: valid
            "",  # 2: skipped
            "no delimiter here",  # 3: error
            "Song B – Artist B",  # 4: valid
            "# comment",  # 5: skipped
            "Song C - ",  # 6: error
        ]

        # Act
        result = parse_lines(lines)

        # Assert
        assert isinstance(result, ParseResult)
        assert len(result.tracks) == 2
        assert len(result.errors) == 2
        assert result.skipped == 2
        assert [e.line_no for e in result.errors] == [3, 6]

    def test_line_numbers_are_one_based(self):
        # Arrange
        lines = ["Song - Artist"]

        # Act
        result = parse_lines(lines)

        # Assert
        assert len(result.tracks) == 1
        assert result.tracks[0].line_no == 1

    def test_strips_crlf_line_endings(self):
        # Arrange
        lines = ["Song - Artist\r\n", "Other - Band\r\n"]

        # Act
        result = parse_lines(lines)

        # Assert
        assert len(result.tracks) == 2
        assert result.tracks[0].raw == "Song - Artist"
        assert result.tracks[1].raw == "Other - Band"

    def test_order_is_propagated_to_tracks(self):
        # Arrange
        lines = ["Artist - Song"]

        # Act
        result = parse_lines(lines, order="artist-first")

        # Assert
        assert result.tracks[0].candidates == (
            CandidateOrder("Song", "Artist"),
        )


# ---------------------------------------------------------------------------
# Неверный order
# ---------------------------------------------------------------------------


class TestInvalidOrder:
    """Недопустимое значение ``order`` → ``ValueError``."""

    @pytest.mark.parametrize("bad_order", ["title-first", "", "AUTO", None])
    def test_parse_line_rejects_invalid_order(self, bad_order):
        # Act / Assert
        with pytest.raises(ValueError):
            parse_line("Song - Artist", order=bad_order)

    @pytest.mark.parametrize("bad_order", ["title-first", "", "AUTO", None])
    def test_parse_lines_rejects_invalid_order(self, bad_order):
        # Act / Assert
        with pytest.raises(ValueError):
            parse_lines(["Song - Artist"], order=bad_order)


# ---------------------------------------------------------------------------
# Публичный API
# ---------------------------------------------------------------------------


class TestPublicApi:
    """Модуль экспортирует ожидаемые имена и константу допустимых order."""

    def test_all_contains_expected_names(self):
        # Arrange
        expected = {
            "CandidateOrder",
            "ParsedTrack",
            "ParseError",
            "ParseResult",
            "parse_line",
            "parse_lines",
        }

        # Act / Assert
        assert expected.issubset(set(parser.__all__))

    def test_valid_orders_constant(self):
        # Arrange / Act / Assert
        assert parser.VALID_ORDERS == ("composer-first", "artist-first", "auto")

    def test_result_types_are_public(self):
        # Arrange / Act
        track = parse_line("Song - Artist", order="composer-first")

        # Assert
        assert isinstance(track, ParsedTrack)
        assert isinstance(track.candidates[0], CandidateOrder)
