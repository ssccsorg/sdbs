"""Command-level tests for ``sdb build``."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from sdb.cli import main

SDBS_SRC = Path(__file__).resolve().parents[2] / "src"


def _run_build(argv: list[str]) -> int:
    try:
        main(["build", *argv])
        return 0
    except SystemExit as e:
        code = e.code if e.code is not None else 0
        return code if isinstance(code, int) else 1


def _build_env() -> dict[str, str]:
    env = os.environ.copy()
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(SDBS_SRC) + (f":{existing}" if existing else "")
    return env


class TestBuildDefaults:
    """``sdb build`` defaults."""

    def test_build_current_dir_all_targets(self) -> None:
        with (
            patch("sdb.cli.build_module.initialize_config"),
            patch("sdb.cli.build_module.build_targets") as mock_build,
            patch("sdb.cli.build_module.BUILD_FUNCTIONS", {"doc": lambda: True}),
        ):
            mock_build.return_value = True
            code = _run_build([])
            assert code == 0
            mock_build.assert_called_once()

    def test_build_specific_target(self, tmp_path: Path) -> None:
        docs_root = tmp_path / "docs"
        docs_root.mkdir()
        with (
            patch("sdb.cli.build_module.initialize_config"),
            patch("sdb.cli.build_module.parse_targets") as mock_parse,
            patch("sdb.cli.build_module.validate_targets") as mock_validate,
            patch("sdb.cli.build_module.build_targets") as mock_build,
            patch("sdb.cli.build_module.BUILD_FUNCTIONS", {"doc": lambda: True}),
        ):
            mock_parse.return_value = ["whitepaper"]
            mock_validate.return_value = ["whitepaper"]
            mock_build.return_value = True
            code = _run_build(
                [str(docs_root), "whitepaper", "--website", "-j", "4"]
            )
            assert code == 0
            mock_parse.assert_called_once_with(["whitepaper"])
            _kwargs: Any = mock_build.call_args.kwargs
            assert _kwargs["max_jobs"] == 4
            assert _kwargs["website"] is True

    def test_build_clean_not_a_target(self, tmp_path: Path) -> None:
        """sdb build <dir> clean no longer triggers cleanup; clean is not a build target."""
        docs_root = tmp_path / "docs"
        docs_root.mkdir()
        with (
            patch("sdb.cli.build_module.initialize_config"),
            patch("sdb.cli.build_module.validate_targets") as mock_val,
        ):
            mock_val.side_effect = SystemExit(1)
            code = _run_build([str(docs_root), "clean"])
            assert code == 1
            mock_val.assert_called_once()


class TestShortNameOverload:
    """A name the target lookup misses is resolved as a short name.

    The overload is consulted only on a miss, so a run that names targets
    exactly does no extra work.
    """

    TARGET_CONFIG = {"section-map": {"qmd": "section/map.qmd"}}

    def _docs(self, tmp_path: Path) -> Path:
        docs_root = tmp_path / "docs"
        document = docs_root / "section" / "map.qmd"
        document.parent.mkdir(parents=True)
        document.write_text("---\ntitle: m\n---\n", encoding="utf-8")
        return docs_root

    def _document(self, docs_root: Path) -> Path:
        return docs_root / "section" / "map.qmd"

    @pytest.mark.parametrize("extra", [[], ["--website"]])
    def test_a_short_name_resolves_to_its_target(
        self, tmp_path: Path, extra: list[str]
    ) -> None:
        docs_root = self._docs(tmp_path)
        with (
            patch("sdb.cli.build_module.initialize_config"),
            patch("sdb.cli.build_module.TARGET_CONFIG", self.TARGET_CONFIG),
            patch(
                "sdb.cli.build_module.BUILD_FUNCTIONS",
                {"section-map": lambda: True},
            ),
            patch("sdb.cli.build_module.EXTERNAL_CONFIG", {}),
            patch(
                "sdb.utils.quick_render.find_qmd_files",
                return_value=[self._document(docs_root)],
            ),
            patch(
                "sdb.cli.build_module.build_targets", return_value=True
            ) as mock_build,
        ):
            code = _run_build([str(docs_root), "map", *extra])
        assert code == 0
        assert mock_build.call_args.kwargs["targets"] == ["section-map"]

    def test_an_exact_target_does_not_scan(self, tmp_path: Path) -> None:
        docs_root = self._docs(tmp_path)
        with (
            patch("sdb.cli.build_module.initialize_config"),
            patch("sdb.cli.build_module.TARGET_CONFIG", self.TARGET_CONFIG),
            patch(
                "sdb.cli.build_module.BUILD_FUNCTIONS",
                {"section-map": lambda: True},
            ),
            patch("sdb.cli.build_module.EXTERNAL_CONFIG", {}),
            patch("sdb.utils.quick_render.find_qmd_files") as mock_find,
            patch("sdb.cli.build_module.build_targets", return_value=True),
        ):
            code = _run_build([str(docs_root), "section-map"])
        assert code == 0
        mock_find.assert_not_called()

    def test_an_unknown_name_keeps_the_target_error(
        self, tmp_path: Path, caplog
    ) -> None:
        docs_root = self._docs(tmp_path)
        with (
            caplog.at_level(logging.ERROR),
            patch("sdb.cli.build_module.initialize_config"),
            patch("sdb.cli.build_module.TARGET_CONFIG", self.TARGET_CONFIG),
            patch(
                "sdb.cli.build_module.BUILD_FUNCTIONS",
                {"section-map": lambda: True},
            ),
            patch("sdb.cli.build_module.EXTERNAL_CONFIG", {}),
            patch("sdb.utils.quick_render.find_qmd_files", return_value=[]),
            patch("sdb.cli.build_module.build_targets") as mock_build,
        ):
            code = _run_build([str(docs_root), "nope"])
        assert code == 1
        mock_build.assert_not_called()
        assert "Unknown target(s): ['nope']" in caplog.text

    def test_only_the_unresolved_name_is_reported(
        self, tmp_path: Path, caplog
    ) -> None:
        docs_root = self._docs(tmp_path)
        with (
            caplog.at_level(logging.ERROR),
            patch("sdb.cli.build_module.initialize_config"),
            patch("sdb.cli.build_module.TARGET_CONFIG", self.TARGET_CONFIG),
            patch(
                "sdb.cli.build_module.BUILD_FUNCTIONS",
                {"section-map": lambda: True},
            ),
            patch("sdb.cli.build_module.EXTERNAL_CONFIG", {}),
            patch("sdb.utils.quick_render.find_qmd_files", return_value=[]),
        ):
            code = _run_build([str(docs_root), "section-map", "nope"])
        assert code == 1
        assert "Unknown target(s): ['nope']" in caplog.text

    @pytest.mark.parametrize("outside", [False, True])
    def test_a_path_outside_the_root_is_not_searched(
        self, tmp_path: Path, outside: bool
    ) -> None:
        docs_root = self._docs(tmp_path)
        name = str(tmp_path / "outside" / "map") if outside else "../map"
        with (
            patch("sdb.cli.build_module.initialize_config"),
            patch("sdb.cli.build_module.TARGET_CONFIG", self.TARGET_CONFIG),
            patch(
                "sdb.cli.build_module.BUILD_FUNCTIONS",
                {"section-map": lambda: True},
            ),
            patch("sdb.cli.build_module.EXTERNAL_CONFIG", {}),
            patch("sdb.utils.quick_render.find_qmd_files") as mock_find,
        ):
            code = _run_build([str(docs_root), name])
        assert code == 1
        mock_find.assert_not_called()

    def test_snapshot_resolves_a_short_name(self, tmp_path: Path) -> None:
        docs_root = self._docs(tmp_path)
        with (
            patch("sdb.cli.build_module.initialize_config"),
            patch("sdb.cli.build_module.TARGET_CONFIG", self.TARGET_CONFIG),
            patch(
                "sdb.cli.build_module.BUILD_FUNCTIONS",
                {"section-map": lambda: True},
            ),
            patch("sdb.cli.build_module.EXTERNAL_CONFIG", {}),
            patch(
                "sdb.utils.quick_render.find_qmd_files",
                return_value=[self._document(docs_root)],
            ),
            patch(
                "sdb.cli.build_module.refresh_cache_for_target",
                return_value=True,
            ) as mock_refresh,
        ):
            code = _run_build([str(docs_root), "snapshot", "map"])
        assert code == 0
        assert mock_refresh.call_args.args[0] == "section-map"

    def test_a_fragment_prefers_whole_path_segments(
        self, tmp_path: Path
    ) -> None:
        """'tagma/index' selects syntagma/tagma/index.qmd, not syntagma/index.qmd."""
        docs_root = tmp_path / "docs"
        (docs_root / "syntagma" / "tagma").mkdir(parents=True)
        (docs_root / "syntagma" / "index.qmd").write_text(
            "---\ntitle: s\n---\n", encoding="utf-8"
        )
        (docs_root / "syntagma" / "tagma" / "index.qmd").write_text(
            "---\ntitle: t\n---\n", encoding="utf-8"
        )
        config = {
            "syntagma-index": {"qmd": "syntagma/index.qmd"},
            "syntagma-tagma-index": {"qmd": "syntagma/tagma/index.qmd"},
        }
        with (
            patch("sdb.cli.build_module.initialize_config"),
            patch("sdb.cli.build_module.TARGET_CONFIG", config),
            patch(
                "sdb.cli.build_module.BUILD_FUNCTIONS",
                {
                    "syntagma-index": lambda: True,
                    "syntagma-tagma-index": lambda: True,
                },
            ),
            patch("sdb.cli.build_module.EXTERNAL_CONFIG", {}),
            patch(
                "sdb.cli.build_module.build_targets", return_value=True
            ) as mock_build,
        ):
            code = _run_build([str(docs_root), "tagma/index"])
        assert code == 0
        assert mock_build.call_args.kwargs["targets"] == [
            "syntagma-tagma-index"
        ]


class TestBuildSequence:
    """``--sequence`` flag forces sequential execution."""

    def test_sequence_flag(self) -> None:
        with (
            patch("sdb.cli.build_module.initialize_config"),
            patch("sdb.cli.build_module.build_targets") as mock_build,
            patch("sdb.cli.build_module.BUILD_FUNCTIONS", {"doc": lambda: True}),
        ):
            mock_build.return_value = True
            code = _run_build([".", "--sequence"])
            assert code == 0
            _kwargs: Any = mock_build.call_args.kwargs
            assert _kwargs["sequence_mode"] is True

    def test_parallel_formats_flag(self) -> None:
        with (
            patch("sdb.cli.build_module.initialize_config"),
            patch("sdb.cli.build_module.build_targets") as mock_build,
            patch("sdb.cli.build_module.BUILD_FUNCTIONS", {"doc": lambda: True}),
        ):
            mock_build.return_value = True
            code = _run_build([".", "--parallel-formats"])
            assert code == 0
            _kwargs: Any = mock_build.call_args.kwargs
            assert _kwargs["single_command"] is False


class TestBuildReal:
    """Real ``sdb build`` against a scaffolded project."""

    @pytest.mark.slow
    def test_scaffold_then_build(self, tmp_path: Path) -> None:
        target = tmp_path / "reality"
        from sdb.cli import main as cli_main
        try:
            cli_main(["init", str(target), "--template", "default"])
        except SystemExit as e:
            assert e.code in (None, 0)
        result = subprocess.run(
            [sys.executable, "-m", "sdb.cli", "build", str(target), "index", "--sequence"],
            capture_output=True, text=True,
            cwd=str(SDBS_SRC.parent), env=_build_env(), timeout=60,
        )
        assert result.returncode == 0, f"Build failed:\n{result.stderr}"
        assert (target / "index.html").exists()
