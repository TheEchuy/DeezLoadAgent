"""Парсинг и нормализация входных строк со списком треков.

Модуль отвечает за разбор строк вида ``"Song - Artist"`` /
``"Artist - Song"`` (разделители ``-``, ``–``, ``—`` — как с пробелами,
так и без), определение порядка полей по флагу ``--order`` и сбор ошибок
по номерам строк без падения процесса.

Публичный API:

* :class:`CandidateOrder` — упорядоченная пара ``(title, artist)``;
* :class:`ParsedTrack` — результат разбора одной строки;
* :class:`ParseError` — ошибка разбора конкретной строки;
* :class:`ParseResult` — агрегированный результат по набору строк;
* :func:`parse_line` — разбор одной строки;
* :func:`parse_lines` — разбор последовательности строк.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, NamedTuple

__all__ = [
    "CandidateOrder",
    "ParsedTrack",
    "ParseError",
    "ParseResult",
    "parse_line",
    "parse_lines",
]

#: Допустимые значения параметра ``order`` (совместимы с CLI-флагом ``--order``).
VALID_ORDERS: tuple[str, ...] = ("composer-first", "artist-first", "auto")

#: Разделители с пробелами вокруг — имеют приоритет над одиночными символами.
_SPACED_DELIMITERS: tuple[str, ...] = (" - ", " – ", " — ")

#: Одиночные символы-разделители (используются, если нет пробельного варианта).
_BARE_DELIMITERS: tuple[str, ...] = ("-", "–", "—")

#: Обрамляющие кавычки, которые снимаются при нормализации части строки.
_QUOTE_PAIRS: tuple[tuple[str, str], ...] = (
    ('"', '"'),
    ("«", "»"),
    ("“", "”"),
    ("„", "“"),
    ("'", "'"),
)

#: Все символы кавычек из :data:`_QUOTE_PAIRS` — используется для распознавания
#: частей, состоящих исключительно из кавычек (такие части считаются пустыми).
_QUOTE_CHARS: frozenset[str] = frozenset(
    char for pair in _QUOTE_PAIRS for char in pair
)


def _validate_order(order: str) -> None:
    """Проверяет допустимость значения ``order``.

    Единая точка валидации для :func:`parse_line` и :func:`parse_lines`,
    чтобы текст ошибки не дублировался.

    :param order: проверяемое значение порядка полей.
    :raises ValueError: если ``order`` не входит в :data:`VALID_ORDERS`.
    """
    if order not in VALID_ORDERS:
        raise ValueError(
            f"недопустимый order={order!r}; ожидается одно из {VALID_ORDERS}"
        )


class CandidateOrder(NamedTuple):
    """Один вариант интерпретации строки как пары ``(title, artist)``.

    :param title: название композиции.
    :param artist: исполнитель.
    """

    title: str
    artist: str


class ParsedTrack(NamedTuple):
    """Результат разбора одной входной строки.

    :param line_no: номер строки во входе (1-based; ``0`` — если не задан).
    :param raw: исходная строка без изменений.
    :param candidates: один или два варианта интерпретации. Для режима
        ``auto`` — оба порядка, для фиксированных режимов — один.
    """

    line_no: int
    raw: str
    candidates: tuple[CandidateOrder, ...]


class ParseError(Exception):
    """Ошибка разбора одной входной строки.

    :param line_no: номер строки во входе (1-based).
    :param raw: исходная строка.
    :param reason: человекочитаемая причина ошибки.
    """

    def __init__(self, line_no: int, raw: str, reason: str) -> None:
        self.line_no = line_no
        self.raw = raw
        self.reason = reason
        super().__init__(f"строка {line_no}: {reason}: {raw!r}")


@dataclass
class ParseResult:
    """Агрегированный результат разбора набора строк.

    :param tracks: успешно разобранные треки.
    :param errors: ошибки разбора отдельных строк.
    :param skipped: количество пропущенных строк (пустые и ``#``-комментарии).
    """

    tracks: list[ParsedTrack] = field(default_factory=list)
    errors: list[ParseError] = field(default_factory=list)
    skipped: int = 0


def _normalize_part(value: str) -> str:
    """Нормализует часть строки.

    Выполняет: ``strip``, сжатие внутренних пробелов и снятие обрамляющих
    кавычек (``"…"``, ``«…»``, ``“…”``, ``„…“``, ``'…'``). Часть, состоящая
    исключительно из символов кавычек (например ``'"'`` или ``'«'``),
    считается пустой и нормализуется в ``""``.

    :param value: исходная часть строки.
    :returns: нормализованная строка (возможно, пустая).
    """
    result = " ".join(value.split())
    stripped_quotes = True
    while stripped_quotes and len(result) >= 2:
        stripped_quotes = False
        for opening, closing in _QUOTE_PAIRS:
            if result.startswith(opening) and result.endswith(closing):
                result = " ".join(result[len(opening) : -len(closing)].split())
                stripped_quotes = True
                break
    if result and all(char in _QUOTE_CHARS for char in result):
        return ""
    return result


def _strip_wrapping_quotes(value: str) -> str:
    """Снимает кавычки, обрамляющие всю строку.

    Если ``value`` начинается открывающей и заканчивается парной закрывающей
    кавычкой (``"…"``, ``«…»``, ``“…”``, ``„…“``, ``'…'``), возвращается
    внутреннее содержимое. Снятие выполняется до разбиения на части, чтобы
    разделитель внутри обёрнутой строки корректно обрабатывался.

    Кавычка снимается только когда она действительно обрамляет **всю** строку:
    если внутри между первой и последней кавычкой встречается кавычка того же
    типа (``'"Song" - "Artist"'``), строка не считается обёрнутой — такие
    кавычки снимаются позже, по частям, в :func:`_normalize_part`.

    :param value: исходная строка (уже без ``strip``-отступов).
    :returns: строка без обрамляющих кавычек либо исходная строка.
    """
    if len(value) >= 2:
        for opening, closing in _QUOTE_PAIRS:
            if value.startswith(opening) and value.endswith(closing):
                inner = value[len(opening) : -len(closing)]
                if opening not in inner and closing not in inner:
                    return inner
    return value


def _earliest_match(raw: str, delimiters: tuple[str, ...]) -> tuple[int, int]:
    """Находит самый ранний разделитель из набора.

    :param raw: исходная строка.
    :param delimiters: набор строк-разделителей.
    :returns: пара ``(index, length)`` — позиция и длина первого найденного
        разделителя; ``(-1, 0)``, если ни один не найден.
    """
    best_index = -1
    best_length = 0
    for delimiter in delimiters:
        index = raw.find(delimiter)
        if index != -1 and (best_index == -1 or index < best_index):
            best_index = index
            best_length = len(delimiter)
    return best_index, best_length


def _split_parts(raw: str) -> tuple[str, str] | None:
    """Разбивает строку на две части по первому подходящему разделителю.

    Приоритет отдаётся разделителям с пробелами вокруг (``" - "``,
    ``" – "``, ``" — "``), чтобы не ломать дефисы внутри слов. Если
    пробельного разделителя нет, используется первый одиночный символ
    ``-`` / ``–`` / ``—``.

    .. note::
       Fallback на bare-делитель **намеренно** трактует строку без пробелов
       вокруг разделителя, например ``"A-B"``, как две части ``A`` / ``B``.
       Это осознанное решение ради поддержки ввода без пробелов; при этом
       дефисы внутри слов вроде ``"Jay-Z"`` защищены приоритетом пробельного
       разделителя (``"Jay-Z - 99 Problems"``). Поведение зафиксировано
       тестом ``test_bare_delimiter_without_spaces_is_intentional``.

    :param raw: исходная строка.
    :returns: пара необработанных частей ``(left, right)`` или ``None``,
        если разделитель не найден.
    """
    best_index, best_length = _earliest_match(raw, _SPACED_DELIMITERS)
    if best_index != -1:
        return raw[:best_index], raw[best_index + best_length :]

    best_index, best_length = _earliest_match(raw, _BARE_DELIMITERS)
    if best_index != -1:
        return raw[:best_index], raw[best_index + best_length :]

    return None


def parse_line(raw: str, order: str = "auto", line_no: int = 0) -> ParsedTrack | None:
    """Разбирает одну входную строку в :class:`ParsedTrack`.

    Контракт возврата/ошибок:

    * ``None`` — строка пропускается (пустая после ``strip`` или начинается
      с ``#``), это не ошибка;
    * :class:`ParsedTrack` — успешный разбор; ``raw`` сохраняется как есть;
    * :class:`ParseError` — строка не поддаётся разбору (нет разделителя или
      одна из частей пуста после нормализации, включая части из одних кавычек).

    :param raw: исходная строка вида ``"Song - Artist"`` / ``"Artist - Song"``.
    :param order: порядок полей: ``"composer-first"`` (слева композиция),
        ``"artist-first"`` (слева артист) или ``"auto"`` (оба варианта).
    :param line_no: номер строки во входе (1-based) для диагностики.
    :returns: :class:`ParsedTrack` с одним или двумя кандидатами либо
        ``None`` для пустой строки/комментария.
    :raises ValueError: если ``order`` не входит в :data:`VALID_ORDERS`.
    :raises ParseError: если строку не удалось разбить на две непустые части.
    """
    _validate_order(order)

    stripped = raw.strip()
    if not stripped or stripped.startswith("#"):
        return None

    parts = _split_parts(_strip_wrapping_quotes(stripped))
    if parts is None:
        raise ParseError(line_no, raw, "не найден разделитель '-' / '–' / '—'")

    left = _normalize_part(parts[0])
    right = _normalize_part(parts[1])
    if not left or not right:
        raise ParseError(line_no, raw, "одна из частей пуста после нормализации")

    if order == "composer-first":
        candidates: tuple[CandidateOrder, ...] = (CandidateOrder(left, right),)
    elif order == "artist-first":
        candidates = (CandidateOrder(right, left),)
    else:  # auto
        candidates = (
            CandidateOrder(left, right),
            CandidateOrder(right, left),
        )

    return ParsedTrack(line_no=line_no, raw=raw, candidates=candidates)


def parse_lines(lines: Iterable[str], order: str = "auto") -> ParseResult:
    """Разбирает последовательность строк, собирая треки и ошибки.

    При пакетном разборе из каждой входной строки удаляются только символы
    конца строки (``CRLF``/``LF``), а исходные пробелы сохраняются — именно
    эта строка (без ``CRLF``, но с пробелами) попадает в
    :attr:`ParsedTrack.raw` и :attr:`ParseError.raw`.

    Нумерация строк — 1-based. Пустые строки и ``#``-комментарии
    увеличивают счётчик :attr:`ParseResult.skipped`. Ошибки отдельных
    строк сохраняются в :attr:`ParseResult.errors` и не прерывают разбор.

    :param lines: итерируемая последовательность входных строк.
    :param order: порядок полей: ``"composer-first"``, ``"artist-first"``
        или ``"auto"``.
    :returns: агрегированный :class:`ParseResult`.
    :raises ValueError: если ``order`` не входит в :data:`VALID_ORDERS`.
    """
    _validate_order(order)

    result = ParseResult()
    for line_no, raw in enumerate(lines, start=1):
        line = raw.rstrip("\r\n")
        try:
            track = parse_line(line, order=order, line_no=line_no)
        except ParseError as exc:
            result.errors.append(exc)
            continue
        if track is None:
            result.skipped += 1
        else:
            result.tracks.append(track)
    return result
