"""Тесты модуля нечёткого скоринга DeezLoadAgent (DEEZ-004).

Покрывают нормализацию строк, взвешенную оценку совпадения (веса 0.6/0.4)
и выбор лучшего кандидата :func:`best_match` с детектом неоднозначности.

Все тесты офлайн — сеть не используется.
"""

from __future__ import annotations

import pytest

from deezloadagent import matcher
from deezloadagent.deezer_client import Track
from deezloadagent.matcher import (
    ARTIST_WEIGHT,
    TITLE_WEIGHT,
    MatchResult,
    best_match,
    normalize,
    score,
)


def make_track(
    title: str,
    artist: str,
    track_id: int = 1,
    link: str | None = None,
) -> Track:
    """Собирает :class:`Track` для тестов скоринга."""
    return Track(
        id=track_id,
        title=title,
        artist=artist,
        link=link or f"https://www.deezer.com/track/{track_id}",
    )


# ---------------------------------------------------------------------------
# normalize
# ---------------------------------------------------------------------------


class TestNormalize:
    """Нормализация: регистр, пунктуация, пробелы, Unicode, пустые значения."""

    def test_casefold_lowercases(self):
        # Arrange / Act / Assert
        assert normalize("Bohemian Rhapsody") == "bohemian rhapsody"

    def test_punctuation_becomes_spaces(self):
        # Arrange / Act
        result = normalize("Song, Name! (Remix)")

        # Assert
        assert result == "song name remix"

    def test_internal_whitespace_collapsed(self):
        # Arrange / Act
        result = normalize("  a    b\t\tc\n d ")

        # Assert
        assert result == "a b c d"

    def test_unicode_letters_preserved(self):
        # Arrange / Act
        result = normalize("Группа Крови — Кино")

        # Assert
        assert result == "группа крови кино"

    def test_mixed_punctuation_and_unicode(self):
        # Arrange / Act
        result = normalize("Привет, мир!!!")

        # Assert
        assert result == "привет мир"

    @pytest.mark.parametrize("value", ["", "   ", "\t\n"])
    def test_empty_and_whitespace_return_empty(self, value):
        # Arrange / Act / Assert
        assert normalize(value) == ""

    @pytest.mark.parametrize("value", [None, 0])
    def test_none_like_returns_empty(self, value):
        # Arrange / Act / Assert: ``normalize`` устойчив к ``None``-подобным.
        assert normalize(value) == ""

    def test_pure_punctuation_collapses_to_empty(self):
        # Arrange / Act / Assert
        assert normalize("!!! ??? ...") == ""


# ---------------------------------------------------------------------------
# score
# ---------------------------------------------------------------------------


class TestScore:
    """Взвешенная оценка совпадения запроса и кандидата."""

    def test_identical_title_and_artist_gives_one(self):
        # Arrange
        candidate = make_track("Bohemian Rhapsody", "Queen")

        # Act
        result = score("Bohemian Rhapsody", "Queen", candidate)

        # Assert
        assert result == pytest.approx(1.0)

    def test_case_and_punctuation_insensitive(self):
        # Arrange
        candidate = make_track("Bohemian Rhapsody!", "QUEEN")

        # Act
        result = score("bohemian rhapsody", "queen", candidate)

        # Assert
        assert result == pytest.approx(1.0)

    def test_empty_query_gives_zero(self):
        # Arrange
        candidate = make_track("Bohemian Rhapsody", "Queen")

        # Act
        result = score("", "", candidate)

        # Assert
        assert result == 0.0

    def test_completely_unrelated_gives_zero(self):
        # Arrange
        candidate = make_track("abcdef", "uvwxyz")

        # Act
        result = score("123456", "7890ab", candidate)

        # Assert
        assert 0.0 <= result < 0.3

    def test_partial_match_is_between_zero_and_one(self):
        # Arrange
        candidate = make_track("Bohemian Rhapsody", "Queen")

        # Act
        result = score("Bohemian", "Queen", candidate)

        # Assert
        assert 0.0 < result < 1.0

    def test_title_weight_exceeds_artist_weight(self):
        # Arrange: кандидат A — точное title, чужой artist; кандидат B — наоборот.
        exact_title_candidate = make_track("abcdef", "000000")
        exact_artist_candidate = make_track("000000", "uvwxyz")

        # Act
        title_score = score("abcdef", "uvwxyz", exact_title_candidate)
        artist_score = score("abcdef", "uvwxyz", exact_artist_candidate)

        # Assert: совпадение title даёт больший вклад, чем artist.
        assert title_score > artist_score
        assert title_score == pytest.approx(TITLE_WEIGHT)
        assert artist_score == pytest.approx(ARTIST_WEIGHT)

    def test_weights_sum_to_one(self):
        # Arrange / Act / Assert
        assert TITLE_WEIGHT == pytest.approx(0.6)
        assert ARTIST_WEIGHT == pytest.approx(0.4)
        assert TITLE_WEIGHT + ARTIST_WEIGHT == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# best_match
# ---------------------------------------------------------------------------


class TestBestMatch:
    """Выбор лучшего кандидата: found / not_found / ambiguous."""

    def test_explicit_best_candidate_above_threshold_is_found(self):
        # Arrange
        query_title, query_artist = "Bohemian Rhapsody", "Queen"
        best = make_track("Bohemian Rhapsody", "Queen", track_id=7)
        candidates = [
            make_track("Something Else", "Other", track_id=1),
            best,
        ]

        # Act
        result = best_match(query_title, query_artist, candidates)

        # Assert
        assert isinstance(result, MatchResult)
        assert result.status == "found"
        assert result.track is best
        assert result.score == pytest.approx(1.0)

    def test_all_below_threshold_is_not_found(self):
        # Arrange
        candidates = [
            make_track("Unrelated One", "Band A", track_id=1),
            make_track("Unrelated Two", "Band B", track_id=2),
        ]

        # Act
        result = best_match("Bohemian Rhapsody", "Queen", candidates, threshold=0.72)

        # Assert
        assert result.status == "not_found"
        assert result.track is None
        assert result.score < 0.72

    def test_two_close_candidates_above_threshold_is_ambiguous(self):
        # Arrange: два кандидата с одинаковой оценкой 1.0 — разница 0.
        candidates = [
            make_track("Song", "Band", track_id=1),
            make_track("Song", "Band", track_id=2),
        ]

        # Act
        result = best_match("Song", "Band", candidates)

        # Assert
        assert result.status == "ambiguous"
        assert result.track is not None
        assert result.score == pytest.approx(1.0)

    def test_empty_candidate_list_is_not_found(self):
        # Arrange / Act
        result = best_match("Song", "Band", [])

        # Assert
        assert result.status == "not_found"
        assert result.track is None
        assert result.score == 0.0

    def test_custom_threshold_changes_outcome(self):
        # Arrange: оценка ~0.6 — ниже дефолтного порога, но выше 0.5.
        candidates = [make_track("abcdef", "000000", track_id=1)]
        assert score("abcdef", "uvwxyz", candidates[0]) == pytest.approx(0.6)

        # Act
        default_result = best_match("abcdef", "uvwxyz", candidates)
        custom_result = best_match("abcdef", "uvwxyz", candidates, threshold=0.5)

        # Assert
        assert default_result.status == "not_found"
        assert custom_result.status == "found"

    def test_custom_ambiguous_delta_controls_ambiguity(self):
        # Arrange: второй кандидат близок к первому (разница ~0.057).
        candidates = [
            make_track("song", "band", track_id=1),
            make_track("song", "ban", track_id=2),
        ]

        # Act
        with_default_delta = best_match("song", "band", candidates)
        with_larger_delta = best_match(
            "song", "band", candidates, ambiguous_delta=0.1
        )

        # Assert
        assert with_default_delta.status == "found"
        assert with_larger_delta.status == "ambiguous"

    def test_second_below_threshold_is_not_ambiguous(self):
        # Arrange: лучший точный, второй сильно хуже и ниже порога.
        candidates = [
            make_track("Song", "Band", track_id=1),
            make_track("Completely Different", "Unknown Act", track_id=2),
        ]

        # Act
        result = best_match(
            "Song", "Band", candidates, threshold=0.72, ambiguous_delta=0.5
        )

        # Assert
        assert result.status == "found"
        assert result.track is candidates[0]


# ---------------------------------------------------------------------------
# Публичный API
# ---------------------------------------------------------------------------


class TestPublicApi:
    """Модуль экспортирует ожидаемые публичные имена."""

    def test_all_contains_expected_names(self):
        # Arrange
        expected = {"normalize", "score", "MatchResult", "best_match"}

        # Act / Assert
        assert expected.issubset(set(matcher.__all__))
