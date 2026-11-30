# Changelog

Все значимые изменения проекта DeezLoadAgent документируются в этом файле.

Формат основан на [Keep a Changelog](https://keepachangelog.com/ru/1.1.0/),
проект придерживается [Semantic Versioning](https://semver.org/lang/ru/).

## [Unreleased]

## [0.1.0] - 2026-11-30

Первый публичный релиз.

### Added

- CLI `deezloadagent` (entry point) и запуск через `python -m deezloadagent`.
- Парсинг входных строк `"Композиция - Артист"` / `"Артист - Композиция"`:
  разделители ` - `, ` – `, ` — ` (в т.ч. без пробелов), комментарии `#`,
  пропуск пустых строк, снятие обрамляющих кавычек.
- Автоматическое определение порядка полей (`--order auto`) с fallback-поиском
  по обоим вариантам.
- Клиент публичного Deezer API (search/get_track) с инъекцией транспорта,
  таймаутами, ретраями с экспоненциальным backoff и учётом `Retry-After`.
- Канонические share-ссылки `https://www.deezer.com/track/<id>`.
- Fuzzy-матчинг: взвешенный скоринг (0.6 title / 0.4 artist), порог `--threshold`,
  детект неоднозначности (`ambiguous`).
- Batch-обработка с локальным JSON-кэшем (атомарная запись) и опцией `--no-cache`.
- Вывод в CSV (UTF-8-sig) и TXT.
- Флаги CLI: `--input`, `--output`, `--order`, `--threshold`, `--delay`,
  `--timeout`, `--max-retries`, `--cache/--no-cache`, `--limit`, `--verbose`,
  `--version`.
- Коды возврата: `0` — успех, `1` — частичные/фатальные ошибки API,
  `2` — ошибки аргументов/IO, `130` — прерывание пользователем (`Ctrl+C`).
- Пользовательская документация (`README.md`), инструкции публикации (`PUBLISH.md`),
  пример входа (`examples/tracks.example.txt`), `.env.example`.
- Офлайн-набор тестов на pytest (212 тестов).
