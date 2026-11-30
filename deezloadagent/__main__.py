"""Точка входа для запуска пакета как модуля: ``python -m deezloadagent``."""

import sys

from deezloadagent.cli import main

if __name__ == "__main__":
    sys.exit(main())
