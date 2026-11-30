"""CLI DeezLoadAgent.

Тонкая обёртка над бизнес-логикой пакета: разбирает аргументы, читает
входной файл со списком треков, вызывает :func:`deezloadagent.pipeline.process`
(с кэшем и клиентом Deezer) и записывает результаты в CSV/TXT.

Коды возврата:

* ``0`` — успех (даже если часть треков не найдена);
* ``1`` — были ошибки разбора строк или все треки завершились ошибкой;
* ``2`` — ошибка аргументов / чтения-записи / входного файла;
* ``130`` — прерывание пользователем (``Ctrl+C``).
"""

from __future__ import annotations

import argparse
import logging
import sys
from typing import Sequence

from deezloadagent import __version__
from deezloadagent.deezer_client import DeezerClient, DeezerError
from deezloadagent.parser import ParseResult, parse_lines
from deezloadagent.pipeline import Cache, Result, process
from deezloadagent.writers import write_results

__all__ = ["build_parser", "main"]

#: Путь к файлу кэша по умолчанию (рядом с рабочим каталогом).
DEFAULT_CACHE_PATH = ".deez_cache.json"
#: Выходной файл по умолчанию, если ``--output`` не задан.
DEFAULT_OUTPUT_PATH = "results.csv"

logger = logging.getLogger("deezloadagent")


def build_parser() -> argparse.ArgumentParser:
    """Собирает и возвращает настроенный argparse-парсер CLI."""
    parser = argparse.ArgumentParser(
        prog="deezloadagent",
        description=(
            "Находит треки в Deezer по списку строк вида "
            "'Композиция - Артист' / 'Артист - Композиция' и сохраняет ссылки."
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
        help="показать версию программы и выйти",
    )
    parser.add_argument(
        "--input",
        "-i",
        metavar="PATH",
        default=None,
        help="путь к файлу со списком треков ('-' для чтения из stdin)",
    )
    parser.add_argument(
        "--output",
        "-o",
        metavar="PATH",
        default=None,
        help=(
            "путь к файлу результата (.csv или .txt, формат по расширению); "
            f"по умолчанию {DEFAULT_OUTPUT_PATH}"
        ),
    )
    parser.add_argument(
        "--order",
        choices=["composer-first", "artist-first", "auto"],
        default="auto",
        help="порядок полей во входных строках (по умолчанию: auto)",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=0.72,
        metavar="FLOAT",
        help="порог скоринга совпадения (по умолчанию: 0.72)",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.2,
        metavar="SECONDS",
        help="пауза между HTTP-запросами в секундах (по умолчанию: 0.2)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=10.0,
        metavar="SECONDS",
        help="таймаут HTTP-запроса в секундах (по умолчанию: 10)",
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=3,
        metavar="N",
        help="максимальное число повторных попыток (по умолчанию: 3)",
    )
    # --cache — явное включение кэша (он включён по умолчанию), --no-cache
    # отключает его. Оба флага пишут в один и тот же ``dest="cache"``,
    # поэтому на него завязаны тесты (test_cli_flow.py).
    parser.add_argument(
        "--cache",
        dest="cache",
        action="store_true",
        default=True,
        help="включить локальный кэш JSON (по умолчанию включён)",
    )
    parser.add_argument(
        "--no-cache",
        dest="cache",
        action="store_false",
        help="отключить локальный кэш",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=10,
        metavar="N",
        help="максимум результатов на запрос к Deezer (по умолчанию: 10)",
    )
    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="подробный вывод (уровень DEBUG)",
    )
    return parser


def _configure_logging(verbose: bool) -> None:
    """Настраивает корневой логгер для CLI.

    :param verbose: ``True`` — уровень ``DEBUG``, иначе ``INFO``.
    """
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(levelname)s: %(message)s",
        force=True,
    )


def _read_input(path: str) -> list[str]:
    """Читает строки входного файла.

    :param path: путь к файлу; ``"-"`` — читать из ``stdin``.
    :returns: список строк файла.
    :raises OSError: если файл не удаётся прочитать.
    """
    if path == "-":
        return sys.stdin.read().splitlines()
    with open(path, "r", encoding="utf-8-sig") as handle:
        return handle.readlines()


def _build_client(args: argparse.Namespace) -> DeezerClient:
    """Создаёт клиент Deezer по аргументам CLI."""
    return DeezerClient(
        timeout=args.timeout,
        max_retries=args.max_retries,
        delay=args.delay,
    )


def _build_cache(args: argparse.Namespace) -> Cache:
    """Создаёт кэш по аргументам CLI."""
    if not args.cache:
        return Cache(path=None, enabled=False)
    return Cache(path=DEFAULT_CACHE_PATH, enabled=True)


def _count_statuses(results: Sequence[Result]) -> dict[str, int]:
    """Считает количество результатов по статусам."""
    counts = {"found": 0, "ambiguous": 0, "not_found": 0, "error": 0}
    for result in results:
        if result.status in counts:
            counts[result.status] += 1
    return counts


def _print_summary(
    results: Sequence[Result],
    parsed: ParseResult,
    output_path: str,
) -> None:
    """Печатает краткую сводку по результатам обработки в stdout."""
    counts = _count_statuses(results)
    total = len(results) + len(parsed.errors) + parsed.skipped
    print("Готово.")
    print(f"Всего строк:      {total}")
    print(f"Треков обработано: {len(results)}")
    print(f"  найдено:        {counts['found']}")
    print(f"  неоднозначно:   {counts['ambiguous']}")
    print(f"  не найдено:     {counts['not_found']}")
    print(f"  ошибок:         {counts['error']}")
    print(f"Ошибок разбора:   {len(parsed.errors)}")
    print(f"Пропущено строк:  {parsed.skipped}")
    print(f"Результат:        {output_path}")


def _exit_code(parsed: ParseResult, results: Sequence[Result]) -> int:
    """Вычисляет код возврата по итогам обработки."""
    if parsed.errors:
        return 1
    if results and all(result.status == "error" for result in results):
        return 1
    return 0


def _run(args: argparse.Namespace) -> int:
    """Выполняет основной поток обработки по разобранным аргументам.

    Кэш сохраняется и клиент Deezer закрывается в ``finally`` — даже при
    прерывании (``KeyboardInterrupt``) или фатальной :class:`DeezerError`
    накопленный кэш не теряется, а ресурсы освобождаются. Оба действия
    безопасны: :meth:`Cache.save` — no-op при отключённом кэше, а
    :meth:`DeezerClient.close` подавляет ошибки закрытия транспорта.

    :param args: разобранные аргументы CLI.
    :returns: код выхода процесса (см. документацию модуля).
    """
    if not args.input:
        print(
            "deezloadagent: ошибка — не указан входной файл (--input/-i)",
            file=sys.stderr,
        )
        return 2

    output_path = args.output or DEFAULT_OUTPUT_PATH

    try:
        lines = _read_input(args.input)
    except OSError as exc:
        print(
            f"deezloadagent: не удалось прочитать входной файл "
            f"{args.input!r}: {exc}",
            file=sys.stderr,
        )
        return 2

    try:
        parsed = parse_lines(lines, order=args.order)
    except ValueError as exc:
        print(f"deezloadagent: ошибка разбора аргументов: {exc}", file=sys.stderr)
        return 2

    for error in parsed.errors:
        logger.warning("Ошибка разбора: %s", error)

    client = _build_client(args)
    cache = _build_cache(args)

    try:
        try:
            results = process(
                parsed.tracks,
                client,
                cache,
                threshold=args.threshold,
                limit=args.limit,
                order=args.order,
                logger=logger,
            )
        except DeezerError as exc:
            print(
                f"deezloadagent: фатальная ошибка Deezer API: {exc}",
                file=sys.stderr,
            )
            return 1

        try:
            write_results(results, output_path)
        except ValueError as exc:
            print(f"deezloadagent: {exc}", file=sys.stderr)
            return 2
        except OSError as exc:
            print(
                f"deezloadagent: не удалось записать результат {output_path!r}: {exc}",
                file=sys.stderr,
            )
            return 2

        _print_summary(results, parsed, output_path)
        return _exit_code(parsed, results)
    finally:
        # Идемпотентно и безопасно: сохраняем накопленный кэш и закрываем
        # клиента даже при прерывании/фатальной ошибке. Закрытие вызывается
        # только если метод есть и не должно бросать (фейки в тестах, ошибки
        # транспорта).
        cache.save()
        close = getattr(client, "close", None)
        if callable(close):
            try:
                close()
            except Exception:  # pragma: no cover - finally не должен падать
                logger.debug("Ошибка при закрытии клиента Deezer", exc_info=True)


def main(argv: Sequence[str] | None = None) -> int:
    """Точка входа CLI.

    Весь поток обёрнут в обработку ``KeyboardInterrupt`` — прерывание на
    любом этапе (чтение входа, обработка, запись результата) даёт код 130
    вместо трейсбека.

    :param argv: список аргументов без имени программы; ``None`` означает
        использовать ``sys.argv[1:]``.
    :returns: код выхода процесса (см. документацию модуля).
    """
    parser = build_parser()
    args = parser.parse_args(argv)
    _configure_logging(args.verbose)

    try:
        return _run(args)
    except KeyboardInterrupt:
        print("\ndeezloadagent: прервано пользователем", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
