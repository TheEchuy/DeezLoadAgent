"""Базовые фикстуры для тестов DeezLoadAgent (заглушка для DEEZ-001)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

# Гарантируем импортируемость пакета `deezloadagent` при запуске
# `python -m pytest tests -q` из каталога DeezLoadAgent/ без установки пакета.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))


@pytest.fixture()
def sample_input_lines() -> list[str]:
    """Пример входных строк в обоих возможных порядках."""
    return [
        "Bohemian Rhapsody - Queen",
        "Queen - Bohemian Rhapsody",
        "Imagine – John Lennon",
    ]
