"""Запись результатов обработки в TXT/CSV.

Модуль инкапсулирует слой вывода: сериализацию :class:`~deezloadagent.pipeline.Result`
в плоский CSV и человекочитаемый TXT. Формат выбирается по расширению файла.

Публичный API:

* :func:`write_csv` — запись результатов в CSV (UTF-8-sig, заголовок);
* :func:`write_txt` — запись результатов в человекочитаемый TXT;
* :func:`write_results` — запись с выбором формата по расширению.
"""

from __future__ import annotations

import csv
from typing import Iterable, Sequence

from deezloadagent.pipeline import Result

__all__ = [
    "write_csv",
    "write_txt",
    "write_results",
]

#: Порядок и имена колонок CSV-вывода.
CSV_FIELDS: tuple[str, ...] = (
    "input",
    "query_used",
    "found_title",
    "found_artist",
    "link",
    "status",
    "score",
)

#: Человекочитаемые подписи статусов для TXT-вывода.
_STATUS_LABELS: dict[str, str] = {
    "found": "найдено",
    "not_found": "не найдено",
    "ambiguous": "неоднозначно",
    "error": "ошибка",
}


def write_csv(results: Iterable[Result], path: str) -> None:
    """Записывает результаты в CSV-файл.

    Использует :class:`csv.DictWriter` с заголовком :data:`CSV_FIELDS`,
    кодировку ``utf-8-sig`` (BOM для корректного открытия в Excel) и
    ``newline=""`` (без лишних пустых строк в Windows). ``None``-значения
    сериализуются в пустую строку.

    :param results: результаты обработки.
    :param path: путь к выходному ``.csv``-файлу.
    """
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(CSV_FIELDS))
        writer.writeheader()
        for result in results:
            writer.writerow(
                {
                    "input": result.input,
                    "query_used": result.query_used,
                    "found_title": result.found_title or "",
                    "found_artist": result.found_artist or "",
                    "link": result.link or "",
                    "status": result.status,
                    "score": f"{result.score:.4f}",
                }
            )


def _format_txt_block(result: Result) -> str:
    """Формирует текстовый блок для одного результата.

    :param result: результат обработки.
    :returns: многострочный человекочитаемый блок.
    """
    label = _STATUS_LABELS.get(result.status, result.status)
    lines = [result.input, f"  статус: {label}"]
    if result.status in ("found", "ambiguous") and result.link:
        lines.append(f"  → {result.link}")
        if result.found_title or result.found_artist:
            title = result.found_title or ""
            artist = result.found_artist or ""
            lines.append(f"  совпадение: {title} — {artist} (score {result.score:.4f})")
    elif result.status == "error":
        lines.append(f"  причина: {result.error or 'неизвестная ошибка'}")
    else:
        lines.append("  → не найдено")
    lines.append(f"  query: {result.query_used}")
    return "\n".join(lines)


def write_txt(results: Iterable[Result], path: str) -> None:
    """Записывает результаты в человекочитаемый TXT-файл.

    На каждый результат — блок: исходная строка, статус, ссылка (или причина
    отсутствия/ошибки) и использованный запрос. Блоки разделяются пустой строкой.

    :param results: результаты обработки.
    :param path: путь к выходному ``.txt``-файлу.
    """
    blocks: list[str] = [_format_txt_block(result) for result in results]
    content = "\n\n".join(blocks)
    if content:
        content += "\n"
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(content)


def write_results(results: Iterable[Result], path: str) -> None:
    """Записывает результаты, выбирая формат по расширению файла.

    ``.csv`` → :func:`write_csv`, ``.txt`` → :func:`write_txt`
    (расширение сравнивается без учёта регистра).

    :param results: результаты обработки.
    :param path: путь к выходному файлу.
    :raises ValueError: если расширение не ``.csv`` и не ``.txt``.
    """
    suffix = path.rsplit(".", 1)[-1].lower() if "." in path else ""
    materialized: Sequence[Result] = list(results)
    if suffix == "csv":
        write_csv(materialized, path)
    elif suffix == "txt":
        write_txt(materialized, path)
    else:
        raise ValueError(
            f"неподдерживаемое расширение файла: {path!r}; ожидается .csv или .txt"
        )
