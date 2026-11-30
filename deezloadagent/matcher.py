"""Нечёткий скоринг совпадений треков.

Модуль предоставляет нормализацию строк, функцию оценки совпадения
``(title, artist)`` с результатом Deezer и выбор лучшего кандидата с детектом
неоднозначности. Всё построено на stdlib :class:`difflib.SequenceMatcher`.

Публичный API:

* :func:`normalize` — нормализация строки для сравнения;
* :func:`score` — оценка совпадения запроса и кандидата в ``[0.0, 1.0]``;
* :class:`MatchResult` — результат выбора лучшего кандидата;
* :func:`best_match` — выбор лучшего кандидата из списка.
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass
from typing import Iterable

from deezloadagent.deezer_client import Track

__all__ = [
    "normalize",
    "score",
    "MatchResult",
    "best_match",
]

#: Вес совпадения названия композиции в итоговой оценке.
TITLE_WEIGHT: float = 0.6

#: Вес совпадения исполнителя в итоговой оценке.
ARTIST_WEIGHT: float = 0.4


def normalize(text: str) -> str:
    """Нормализует строку для нечёткого сравнения.

    Выполняет: ``casefold``, ``strip``, сжатие внутренних пробелов и удаление
    пунктуации — остаются только буквы, цифры (Unicode-aware через
    :meth:`str.isalnum`) и одиночные пробелы между токенами.

    :param text: исходная строка (может быть ``None``-подобной пустой).
    :returns: нормализованная строка в нижнем регистре; возможно пустая.
    """
    if not text:
        return ""
    folded = text.casefold()
    cleaned = "".join(
        char if (char.isalnum() or char.isspace()) else " " for char in folded
    )
    return " ".join(cleaned.split())


def _ratio(left: str, right: str) -> float:
    """Возвращает ``SequenceMatcher``-ratio для двух уже нормализованных строк.

    Пустые строки трактуются как полное несовпадение (``0.0``), чтобы не
    получать ложные ``1.0`` при сравнении двух пустых значений.

    :param left: первая нормализованная строка.
    :param right: вторая нормализованная строка.
    :returns: коэффициент схожести в ``[0.0, 1.0]``.
    """
    if not left or not right:
        return 0.0
    return difflib.SequenceMatcher(None, left, right).ratio()


def score(title: str, artist: str, candidate: Track) -> float:
    """Вычисляет оценку совпадения запроса и кандидата из Deezer.

    Итоговая оценка — взвешенная сумма схожести нормализованных названия
    (:data:`TITLE_WEIGHT`) и исполнителя (:data:`ARTIST_WEIGHT`).

    :param title: название искомой композиции.
    :param artist: имя искомого исполнителя.
    :param candidate: кандидат результата Deezer.
    :returns: оценка совпадения в диапазоне ``[0.0, 1.0]``.
    """
    title_ratio = _ratio(normalize(title), normalize(candidate.title))
    artist_ratio = _ratio(normalize(artist), normalize(candidate.artist))
    return TITLE_WEIGHT * title_ratio + ARTIST_WEIGHT * artist_ratio


@dataclass
class MatchResult:
    """Результат выбора лучшего кандидата.

    :param track: выбранный трек или ``None`` (для ``not_found``).
    :param score: оценка выбранного (лучшего) кандидата в ``[0.0, 1.0]``.
    :param status: статус — ``"found"``, ``"not_found"`` или ``"ambiguous"``.
    """

    track: Track | None
    score: float
    status: str


def best_match(
    title: str,
    artist: str,
    candidates: Iterable[Track],
    threshold: float = 0.72,
    ambiguous_delta: float = 0.05,
) -> MatchResult:
    """Выбирает лучшего кандидата из результатов Deezer.

    Логика:

    * скорит всех кандидатов и берёт лучшего;
    * если ``best_score < threshold`` → ``not_found`` (``track=None``);
    * если есть второй кандидат в пределах ``ambiguous_delta`` от лучшего
      **и** его оценка ``>= threshold`` → ``ambiguous`` (возвращается лучший);
    * иначе → ``found``.

    :param title: название искомой композиции.
    :param artist: имя искомого исполнителя.
    :param candidates: результаты поиска Deezer (возможно пустые).
    :param threshold: минимальная оценка для признания совпадения.
    :param ambiguous_delta: допустимая разница между лучшим и вторым
        кандидатами для признания неоднозначности.
    :returns: :class:`MatchResult` с выбранным треком, оценкой и статусом.
    """
    scored = sorted(
        ((score(title, artist, cand), cand) for cand in candidates),
        key=lambda pair: pair[0],
        reverse=True,
    )
    if not scored:
        return MatchResult(track=None, score=0.0, status="not_found")

    best_score, best_track = scored[0]
    if best_score < threshold:
        return MatchResult(track=None, score=best_score, status="not_found")

    if len(scored) > 1:
        second_score = scored[1][0]
        if second_score >= threshold and (best_score - second_score) <= ambiguous_delta:
            return MatchResult(track=best_track, score=best_score, status="ambiguous")

    return MatchResult(track=best_track, score=best_score, status="found")
