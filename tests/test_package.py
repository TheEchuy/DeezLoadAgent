"""Smoke-тесты пакета DeezLoadAgent (DEEZ-001).

Проверяют, что пакет и модули-заглушки импортируются без ошибок и что
версия соответствует ожидаемой. Сеть не используется.
"""

from __future__ import annotations

import importlib
import re

import pytest

import deezloadagent


class TestPackageMetadata:
    """Пакет импортируется и отдаёт корректную версию."""

    def test_version_is_semver(self):
        # Assert
        version = deezloadagent.__version__
        assert version
        assert re.fullmatch(r"\d+\.\d+\.\d+", version), version

    def test_all_contains_version(self):
        # Assert
        assert "__version__" in deezloadagent.__all__


@pytest.mark.parametrize(
    "module_name",
    [
        "deezloadagent.parser",
        "deezloadagent.deezer_client",
        "deezloadagent.matcher",
        "deezloadagent.pipeline",
    ],
)
class TestModulesImport:
    """Модули-заглушки должны импортироваться без ошибок."""

    def test_module_imports(self, module_name):
        # Act
        module = importlib.import_module(module_name)

        # Assert
        assert module is not None


class TestModulePublicApi:
    """У модулей-заглушек присутствуют заявленные публичные символы."""

    def test_parser_exports_parse_line(self):
        # Act
        from deezloadagent import parser

        # Assert
        assert callable(parser.parse_line)
        assert "parse_line" in parser.__all__

    def test_deezer_client_exports_client(self):
        # Act
        from deezloadagent import deezer_client

        # Assert
        assert hasattr(deezer_client, "DeezerClient")
        assert "Track" in deezer_client.__all__
        assert hasattr(deezer_client, "Track")

    def test_matcher_exports_score(self):
        # Act
        from deezloadagent import matcher

        # Assert
        assert callable(matcher.score)

    def test_pipeline_exports_process(self):
        # Act
        from deezloadagent import pipeline

        # Assert
        assert callable(pipeline.process)
        assert hasattr(pipeline, "Result")
        assert "Result" in pipeline.__all__
