"""Tests for sdb.utils.quick_render (``sdb render`` subcommand)."""

from __future__ import annotations

import logging
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from sdb.utils.quick_render import find_qmd_files, quick_render, render_qmd


def _engine_exclude_patterns() -> list:
    """The patterns discovery applies whatever a project's build.yml declares."""
    from sdb.config import DISCOVERY_EXCLUDE_PATTERNS
    return list(DISCOVERY_EXCLUDE_PATTERNS)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def qmd_tree(tmp_path: Path) -> Path:
    """Create a temporary .qmd file tree simulating a small docs project.

    Layout::

        root/
          docs/
            projects/
              section/
                chapter/
                  map/
                    index.qmd
                  index.qmd
                _include/
                  bench/
                    fig-bench-map-batch.qmd
                    fig-bench-map-bridge.qmd
                    fig-bench-map-get.qmd
                    fig-bench-map-insert.qmd
            whitepaper/
              whitepaper.qmd
    """
    files = {
        "docs/subject/alpha/beta.qmd": "---\ntitle: Beta\n---\n\nContent\n",
        "docs/subject/alpha/index.qmd": "---\ntitle: Index\n---\n\nContent\n",
        "docs/subject/alpha/_inc/chart-beta-data.qmd": "---\ntitle: Beta Data\n---\n",
        "docs/subject/alpha/_inc/chart-beta-view.qmd": "---\ntitle: Beta View\n---\n",
        "docs/subject/alpha/_inc/chart-beta-query.qmd": "---\ntitle: Beta Query\n---\n",
        "docs/subject/alpha/_inc/chart-beta-export.qmd": "---\ntitle: Beta Export\n---\n",
        "docs/report/report.qmd": "---\ntitle: Report\n---\n",
        "docs/reference/prefix-beta.qmd": "---\ntitle: Prefix Beta\n---\n",
    }
    for rel, content in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    return tmp_path


# ============================================================================
# find_qmd_files
# ============================================================================


class TestFindQmdFiles:
    """Tests for the file-search logic."""

    def test_no_qmd_files(self, tmp_path: Path) -> None:
        """Empty directory yields no matches."""
        assert find_qmd_files("any", root=tmp_path) == []

    def test_exact_match(self, qmd_tree: Path) -> None:
        """Stem exactly equals pattern."""
        matches = find_qmd_files("beta", root=qmd_tree)
        assert len(matches) >= 1
        assert matches[0].name == "beta.qmd"

    def test_exact_match_first_in_order(self, qmd_tree: Path) -> None:
        """Exact match is always first in the result list."""
        matches = find_qmd_files("beta", root=qmd_tree)
        assert matches[0].stem == "beta"

    def test_suffix_match(self, qmd_tree: Path) -> None:
        """Stem ends with pattern (but is not exact)."""
        matches = find_qmd_files("beta", root=qmd_tree)
        suffix_matches = [m for m in matches if m.stem != "beta" and m.stem.endswith("beta")]
        assert len(suffix_matches) == 1
        assert suffix_matches[0].stem == "prefix-beta"

    def test_substring_match(self, qmd_tree: Path) -> None:
        """Pattern appears anywhere in stem."""
        matches = find_qmd_files("report", root=qmd_tree)
        assert len(matches) == 1
        assert matches[0].stem == "report"

    def test_path_fragment(self, qmd_tree: Path) -> None:
        """Pattern with slash is treated as relative path fragment."""
        matches = find_qmd_files("alpha/beta", root=qmd_tree)
        assert len(matches) == 1
        assert matches[0].name == "beta.qmd"

    def test_path_fragment_nested(self, qmd_tree: Path) -> None:
        """Pattern with deeper slash finds nested match."""
        matches = find_qmd_files("subject/alpha", root=qmd_tree)
        assert len(matches) == 6  # all files under docs/subject/alpha/
        assert all("alpha" in str(m.relative_to(qmd_tree)) for m in matches)

    def test_path_fragment_prefers_whole_segments(self, tmp_path: Path) -> None:
        """A whole-segment match outranks a substring match.

        ``tagma/index`` reaches ``syntagma/tagma/index.qmd`` first and keeps
        ``syntagma/index.qmd`` as the substring fallback, where ``tagma`` is
        only the tail of ``syntagma``.
        """
        (tmp_path / "syntagma" / "tagma").mkdir(parents=True)
        (tmp_path / "syntagma" / "index.qmd").write_text("---\n")
        (tmp_path / "syntagma" / "tagma" / "index.qmd").write_text("---\n")
        matches = find_qmd_files("tagma/index", root=tmp_path)
        assert [m.relative_to(tmp_path).as_posix() for m in matches] == [
            "syntagma/tagma/index.qmd",
            "syntagma/index.qmd",
        ]

    def test_path_fragment_keeps_a_substring_fallback(
        self, tmp_path: Path
    ) -> None:
        """A fragment still finds a file when no whole-segment match exists."""
        (tmp_path / "syntagma").mkdir()
        (tmp_path / "syntagma" / "index.qmd").write_text("---\n")
        matches = find_qmd_files("tagma/index", root=tmp_path)
        assert [m.name for m in matches] == ["index.qmd"]

    def test_path_fragment_keeps_a_partial_last_segment(
        self, tmp_path: Path
    ) -> None:
        """Directory parts are whole segments; the last part still matches a stem."""
        (tmp_path / "chapter").mkdir()
        (tmp_path / "chapter" / "map.qmd").write_text("---\n")
        matches = find_qmd_files("chapter/ma", root=tmp_path)
        assert [m.name for m in matches] == ["map.qmd"]

    def test_no_match(self, qmd_tree: Path) -> None:
        """Pattern that matches nothing returns empty list."""
        assert find_qmd_files("nonexistent", root=qmd_tree) == []

    def test_match_prioritization(self, qmd_tree: Path) -> None:
        """Result order: exact > suffix > substring."""
        matches = find_qmd_files("beta", root=qmd_tree)
        assert matches[0].stem == "beta"  # exact first
        assert matches[1].stem == "prefix-beta"  # suffix second
        # Remainder are substring matches (none ends with 'beta')
        for i in range(2, len(matches)):
            assert not matches[i].stem.endswith("beta")

    def test_case_sensitivity(self, qmd_tree: Path) -> None:
        """Pattern matching is case-sensitive (stem comparison)."""
        matches_lower = find_qmd_files("beta", root=qmd_tree)
        matches_upper = find_qmd_files("BETA", root=qmd_tree)
        assert len(matches_lower) > 0
        assert len(matches_upper) == 0

    def test_only_qmd_files_considered(self, tmp_path: Path) -> None:
        """Non-.qmd files are ignored."""
        (tmp_path / "notes.md").write_text("# Notes")
        (tmp_path / "data.txt").write_text("data")
        (tmp_path / "chapter.qmd").write_text("---\ntitle: C\n---\n")
        matches = find_qmd_files("chapter", root=tmp_path)
        assert len(matches) == 1
        assert matches[0].name == "chapter.qmd"

    def test_root_defaults_to_cwd(self) -> None:
        """When root is None, uses current working directory."""
        result = find_qmd_files("__no_such_file__")
        assert result == []

    def test_dot_in_stem(self, tmp_path: Path) -> None:
        """File stem containing a dot is handled correctly."""
        d = tmp_path / "sub"
        d.mkdir()
        (d / "my.file.qmd").write_text("---\n")
        (d / "my.file.test.qmd").write_text("---\n")
        matches = find_qmd_files("file", root=tmp_path)
        assert len(matches) == 2

    def test_exclude_patterns_excludes_files(self, tmp_path: Path) -> None:
        """Files matching exclude patterns are omitted."""
        (tmp_path / "visible.qmd").write_text("---\n")
        inc = tmp_path / "_inc"
        inc.mkdir()
        (inc / "hidden.qmd").write_text("---\n")
        matches = find_qmd_files("hidden", root=tmp_path)
        assert len(matches) == 1  # without exclude, found
        matches_excluded = find_qmd_files(
            "hidden", root=tmp_path, exclude_patterns=["**/_inc/**"]
        )
        assert len(matches_excluded) == 0  # with exclude, hidden

    def test_exclude_keeps_visible(self, tmp_path: Path) -> None:
        """Exclude patterns do not affect non-matching files."""
        (tmp_path / "main.qmd").write_text("---\n")
        matches = find_qmd_files(
            "main", root=tmp_path, exclude_patterns=["**/_inc/**"]
        )
        assert len(matches) == 1
        assert matches[0].name == "main.qmd"


# ============================================================================
# find_build_yml
# ============================================================================


    def test_path_fragment_prioritized_dir_only(self, qmd_tree: Path) -> None:
        """Pattern with path separator searches only the prioritized directory
        and returns on first match without scanning the full tree."""
        matches = find_qmd_files("alpha/beta", root=qmd_tree)
        assert len(matches) == 1
        # Must find beta.qmd under alpha/, not any other beta.qmd elsewhere
        rel = matches[0].relative_to(qmd_tree)
        assert "alpha" in str(rel)
        assert matches[0].name == "beta.qmd"

    def test_path_fragment_prio_dir_not_found_falls_back(self, tmp_path: Path) -> None:
        target = tmp_path / "other" / "target.qmd"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("---")
        matches = find_qmd_files("nonexistent/target", root=tmp_path)
        assert len(matches) == 0

    def test_path_fragment_prio_dir_no_match_fallback_finds_elsewhere(self, tmp_path: Path) -> None:
        """Prioritized dir has no match, but a file elsewhere matches the pattern."""
        # prio/sub/ exists but contains no match for "sub/target"
        prio_file = tmp_path / "prio" / "sub" / "other.qmd"
        prio_file.parent.mkdir(parents=True, exist_ok=True)
        prio_file.write_text("---")
        # A file elsewhere matches "sub/target" via substring
        # e.g. root/target/sub/target.qmd
        fallback_file = tmp_path / "target" / "sub" / "target.qmd"
        fallback_file.parent.mkdir(parents=True, exist_ok=True)
        fallback_file.write_text("---")
        matches = find_qmd_files("sub/target", root=tmp_path)
        assert len(matches) == 1
        assert "target.qmd" in matches[0].name

    def test_in_current_dir(self, tmp_path: Path) -> None:
        """build.yml in the start directory is found."""
        build_yml = tmp_path / "build.yml"
        build_yml.write_text("exclude: []")
        from sdb.utils.quick_render import find_build_yml
        result = find_build_yml(tmp_path)
        assert result == build_yml

    def test_in_subdirectory(self, tmp_path: Path) -> None:
        """build.yml in an immediate subdirectory is found."""
        sub = tmp_path / "docs"
        sub.mkdir()
        build_yml = sub / "build.yml"
        build_yml.write_text("exclude: []")
        from sdb.utils.quick_render import find_build_yml
        result = find_build_yml(tmp_path)
        assert result == build_yml

    def test_in_parent(self, tmp_path: Path) -> None:
        """build.yml in a parent directory is found (walk up)."""
        nested = tmp_path / "a" / "b" / "c"
        nested.mkdir(parents=True)
        build_yml = tmp_path / "build.yml"
        build_yml.write_text("exclude: []")
        from sdb.utils.quick_render import find_build_yml
        result = find_build_yml(nested)
        assert result == build_yml

    def test_not_found(self, tmp_path: Path) -> None:
        """No build.yml anywhere returns None."""
        from sdb.utils.quick_render import find_build_yml
        result = find_build_yml(tmp_path)
        assert result is None

    def test_prefers_current_over_subdirectory(self, tmp_path: Path) -> None:
        """build.yml in start directory takes priority over subdirectory."""
        current_build = tmp_path / "build.yml"
        current_build.write_text("exclude: [\"current\"]")
        sub = tmp_path / "docs"
        sub.mkdir()
        sub_build = sub / "build.yml"
        sub_build.write_text("exclude: [\"sub\"]")
        from sdb.utils.quick_render import find_build_yml
        result = find_build_yml(tmp_path)
        assert result == current_build


# ============================================================================
# load_exclude_patterns
# ============================================================================


class TestLoadExcludePatterns:
    """Patterns a preview skips, from the engine and from build.yml.

    A cache holds a copy of the document it serves, so a preview that read one
    would offer the same document twice.  The engine's own patterns therefore
    hold on every path out of the loader, whatever the project wrote down.
    """

    def test_loads_patterns(self, tmp_path: Path) -> None:
        """Patterns from build.yml lead the engine's own, which stay present."""
        build_yml = tmp_path / "build.yml"
        build_yml.write_text("exclude:\n  - \"**/_include\"\n  - \"*.bak\"")
        from sdb.utils.quick_render import load_exclude_patterns
        patterns = load_exclude_patterns(build_yml)
        assert "**/_include" in patterns
        assert "*.bak" in patterns

    def test_the_build_directories_are_always_excluded(self, tmp_path: Path) -> None:
        """A project's list adds to the engine's instead of replacing it."""
        build_yml = tmp_path / "build.yml"
        build_yml.write_text("exclude:\n  - \"*.bak\"")
        from sdb.utils.quick_render import load_exclude_patterns
        patterns = load_exclude_patterns(build_yml)
        for engine_pattern in _engine_exclude_patterns():
            assert engine_pattern in patterns

    def test_no_exclude_key(self, tmp_path: Path) -> None:
        """build.yml without an exclude key still excludes the build's folders."""
        build_yml = tmp_path / "build.yml"
        build_yml.write_text("target_config:\n  test:\n    c2pa: true")
        from sdb.utils.quick_render import load_exclude_patterns
        assert load_exclude_patterns(build_yml) == _engine_exclude_patterns()

    def test_empty_file(self, tmp_path: Path) -> None:
        """An empty build.yml still excludes the build's folders."""
        build_yml = tmp_path / "build.yml"
        build_yml.write_text("")
        from sdb.utils.quick_render import load_exclude_patterns
        assert load_exclude_patterns(build_yml) == _engine_exclude_patterns()

    def test_missing_file(self, tmp_path: Path) -> None:
        """A build.yml that does not exist still excludes the build's folders."""
        from sdb.utils.quick_render import load_exclude_patterns
        assert load_exclude_patterns(tmp_path / "nonexistent.yml") == _engine_exclude_patterns()


# ============================================================================
# render_qmd
# ============================================================================


class TestRenderQmd:
    """Tests for single-file Quarto rendering."""

    def test_file_not_found(self, tmp_path: Path) -> None:
        """Non-existent file returns False."""
        assert render_qmd(tmp_path / "nonexistent.qmd") is False

    @patch("sdb.utils.quick_render.subprocess.run")
    def test_render_success(self, mock_run: MagicMock, tmp_path: Path) -> None:
        """Successful quarto render returns True."""
        qmd = tmp_path / "doc.qmd"
        qmd.write_text("---\ntitle: T\n---\n")

        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "Output created."
        mock_result.stderr = ""
        mock_run.return_value = mock_result

        assert render_qmd(qmd) is True
        mock_run.assert_called_once()
        args, _ = mock_run.call_args
        assert args[0] == ["quarto", "render", str(qmd)]

    @patch("sdb.utils.quick_render.subprocess.run")
    def test_render_failure(self, mock_run: MagicMock, tmp_path: Path) -> None:
        """Failed quarto render returns False."""
        qmd = tmp_path / "doc.qmd"
        qmd.write_text("---\n")

        mock_result = MagicMock()
        mock_result.returncode = 1
        mock_result.stdout = ""
        mock_result.stderr = "Error!"
        mock_run.return_value = mock_result

        assert render_qmd(qmd) is False

    @patch("sdb.utils.quick_render.subprocess.run")
    def test_render_with_format(self, mock_run: MagicMock, tmp_path: Path) -> None:
        """Format argument is passed as --to."""
        qmd = tmp_path / "doc.qmd"
        qmd.write_text("---\n")

        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = ""
        mock_result.stderr = ""
        mock_run.return_value = mock_result

        assert render_qmd(qmd, format="pdf") is True
        args, _ = mock_run.call_args
        assert "--to" in args[0]
        to_idx = args[0].index("--to")
        assert args[0][to_idx + 1] == "pdf"

    @patch("sdb.utils.quick_render.subprocess.run")
    def test_cwd_default_is_parent(self, mock_run: MagicMock, tmp_path: Path) -> None:
        """Default cwd is the file's parent directory."""
        nested = tmp_path / "sub"
        nested.mkdir()
        qmd = nested / "doc.qmd"
        qmd.write_text("---\n")

        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = ""
        mock_result.stderr = ""
        mock_run.return_value = mock_result

        assert render_qmd(qmd) is True
        _, kwargs = mock_run.call_args
        assert kwargs["cwd"] == nested

    @patch("sdb.utils.quick_render.subprocess.run")
    def test_cwd_explicit(self, mock_run: MagicMock, tmp_path: Path) -> None:
        """Explicit cwd is passed to subprocess."""
        qmd = tmp_path / "doc.qmd"
        qmd.write_text("---\n")
        custom_cwd = tmp_path / "other"
        custom_cwd.mkdir()

        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = ""
        mock_result.stderr = ""
        mock_run.return_value = mock_result

        assert render_qmd(qmd, cwd=custom_cwd) is True
        _, kwargs = mock_run.call_args
        assert kwargs["cwd"] == custom_cwd

    @patch("sdb.utils.quick_render.subprocess.run")
    def test_quarto_not_found(self, mock_run: MagicMock, tmp_path: Path) -> None:
        """FileNotFoundError from subprocess returns False."""
        qmd = tmp_path / "doc.qmd"
        qmd.write_text("---\n")
        mock_run.side_effect = FileNotFoundError("quarto not found")

        assert render_qmd(qmd) is False

    @patch("sdb.utils.quick_render.subprocess.run")
    def test_unexpected_exception(self, mock_run: MagicMock, tmp_path: Path) -> None:
        """Generic exception returns False."""
        qmd = tmp_path / "doc.qmd"
        qmd.write_text("---\n")
        mock_run.side_effect = PermissionError("Access denied")

        assert render_qmd(qmd) is False


# ============================================================================
# select_qmd_files
# ============================================================================


class TestSelectQmdFiles:
    """Tests for the selection-only front-end."""

    def test_no_match_returns_none(self, qmd_tree: Path) -> None:
        """No matching .qmd files returns None."""
        from sdb.utils.quick_render import select_qmd_files
        result = select_qmd_files("nonexistent", root=qmd_tree)
        assert result is None

    def test_single_match_no_prompt(self, qmd_tree: Path) -> None:
        """Single match returns list with one file even with prompt=True."""
        from sdb.utils.quick_render import select_qmd_files
        result = select_qmd_files("report", root=qmd_tree, prompt=True)
        assert result is not None
        assert len(result) == 1
        assert result[0].name == "report.qmd"

    def test_prompt_false_returns_all(self, qmd_tree: Path) -> None:
        """With prompt=False, all matches are returned."""
        from sdb.utils.quick_render import select_qmd_files
        result = select_qmd_files("beta", root=qmd_tree, prompt=False)
        assert result is not None
        assert len(result) == 6  # exact 1 + suffix 1 + substring 4

    @patch("builtins.input")
    def test_prompt_enter_selects_first(
        self, mock_input: MagicMock, qmd_tree: Path
    ) -> None:
        """Enter key selects the first match."""
        from sdb.utils.quick_render import select_qmd_files
        mock_input.return_value = ""
        result = select_qmd_files("beta", root=qmd_tree, prompt=True)
        assert result is not None
        assert len(result) == 1
        assert result[0].stem == "beta"

    @patch("builtins.input")
    def test_prompt_q_returns_none(
        self, mock_input: MagicMock, qmd_tree: Path
    ) -> None:
        """.q' cancels and returns None."""
        from sdb.utils.quick_render import select_qmd_files
        mock_input.return_value = "q"
        result = select_qmd_files("beta", root=qmd_tree, prompt=True)
        assert result is None

    @patch("builtins.input")
    def test_prompt_a_returns_all(
        self, mock_input: MagicMock, qmd_tree: Path
    ) -> None:
        """'a' selects all matches."""
        from sdb.utils.quick_render import select_qmd_files
        mock_input.return_value = "a"
        result = select_qmd_files("beta", root=qmd_tree, prompt=True)
        assert result is not None
        assert len(result) == 6

    def test_label_in_output(self, qmd_tree: Path, capsys) -> None:
        """Label is printed in the prompt header when prompt=True and multi-match."""
        from sdb.utils.quick_render import select_qmd_files
        with patch("builtins.input", return_value=""):
            select_qmd_files("beta", root=qmd_tree, prompt=True, label="2/4")
        captured = capsys.readouterr()
        assert "[2/4]" in captured.out


# ============================================================================
# quick_render (integration of find + render)
# ============================================================================


class TestQuickRender:
    """Tests for the orchestration layer."""

    @patch("sdb.utils.quick_render.generate_metadata_for")
    @patch("sdb.utils.quick_render.render_qmd")
    def test_generates_metadata_before_rendering(
        self, mock_render: MagicMock, mock_metadata: MagicMock, qmd_tree: Path
    ) -> None:
        """The preview path writes the metadata file Quarto's header reads."""
        mock_render.return_value = True
        quick_render("report", root=qmd_tree, prompt=False)
        mock_metadata.assert_called_once()
        paths, docs_root = mock_metadata.call_args[0]
        assert [p.name for p in paths] == ["report.qmd"]
        assert docs_root == qmd_tree

    @patch("sdb.utils.quick_render.generate_metadata_for")
    @patch("sdb.utils.quick_render.render_qmd")
    def test_no_match_generates_nothing(
        self, mock_render: MagicMock, mock_metadata: MagicMock, qmd_tree: Path
    ) -> None:
        """No selected document means no metadata work."""
        quick_render("nonexistent", root=qmd_tree)
        mock_metadata.assert_not_called()

    @patch("sdb.utils.quick_render.render_qmd")
    def test_single_match_renders(self, mock_render: MagicMock, qmd_tree: Path) -> None:
        """Single match calls render_qmd once."""
        mock_render.return_value = True
        result = quick_render("report", root=qmd_tree, prompt=False)
        assert result is True
        mock_render.assert_called_once()
        args, _ = mock_render.call_args
        assert args[0].name == "report.qmd"

    @patch("sdb.utils.quick_render.generate_metadata_for")
    @patch("sdb.utils.quick_render.render_qmd")
    def test_metadata_failure_does_not_stop_the_render(
        self, mock_render: MagicMock, mock_metadata: MagicMock,
        qmd_tree: Path, caplog,
    ) -> None:
        """A build input must not take the preview down with it."""
        mock_metadata.side_effect = RuntimeError("boom")
        mock_render.return_value = True
        with caplog.at_level(logging.WARNING):
            assert quick_render("report", root=qmd_tree, prompt=False) is True
        mock_render.assert_called_once()
        assert any("Metadata generation failed" in r.message for r in caplog.records)

    @patch("sdb.utils.quick_render.render_qmd")
    def test_no_match(self, mock_render: MagicMock, qmd_tree: Path) -> None:
        """No matches returns False and does not render."""
        result = quick_render("nonexistent", root=qmd_tree)
        assert result is False
        mock_render.assert_not_called()

    @patch("sdb.utils.quick_render.render_qmd")
    def test_no_qmd_files_in_dir(self, mock_render: MagicMock, tmp_path: Path) -> None:
        """Directory with no .qmd files returns False."""
        result = quick_render("anything", root=tmp_path)
        assert result is False
        mock_render.assert_not_called()

    @patch("sdb.utils.quick_render.render_qmd")
    def test_multiple_matches_all_flag(
        self, mock_render: MagicMock, qmd_tree: Path
    ) -> None:
        """With --all (prompt=False), all matches are rendered."""
        mock_render.return_value = True
        result = quick_render("beta", root=qmd_tree, prompt=False)
        assert result is True
        assert mock_render.call_count == 6

    @patch("sdb.utils.quick_render.render_qmd")
    def test_format_passed_to_render(
        self, mock_render: MagicMock, qmd_tree: Path
    ) -> None:
        """Format argument is forwarded to render_qmd."""
        mock_render.return_value = True
        quick_render("report", root=qmd_tree, format="pdf")
        _, kwargs = mock_render.call_args
        assert kwargs["format"] == "pdf"

    @patch("sdb.utils.quick_render.render_qmd")
    def test_root_passed_to_render(
        self, mock_render: MagicMock, qmd_tree: Path
    ) -> None:
        """Root directory is passed as cwd to render_qmd."""
        mock_render.return_value = True
        quick_render("report", root=qmd_tree)
        _, kwargs = mock_render.call_args
        assert kwargs["cwd"] == qmd_tree

    @patch("sdb.utils.quick_render.render_qmd")
    def test_partial_failure(self, mock_render: MagicMock, qmd_tree: Path) -> None:
        """If one render fails, quick_render returns False but continues."""
        mock_render.side_effect = [True, False, True, True, True, True]
        result = quick_render("beta", root=qmd_tree, prompt=False)
        assert result is False
        assert mock_render.call_count == 6

    @patch("sdb.utils.quick_render.render_qmd")
    def test_defaults_to_cwd(self, mock_render: MagicMock) -> None:
        """When root is None, uses Path.cwd()."""
        mock_render.return_value = True
        result = quick_render("__no_match__")
        assert result is False
        mock_render.assert_not_called()

    # --- prompt behaviour ---------------------------------------------------

    @patch("sdb.utils.quick_render.render_qmd")
    @patch("builtins.input")
    def test_prompt_select_first_on_enter(
        self, mock_input: MagicMock, mock_render: MagicMock, qmd_tree: Path
    ) -> None:
        """Pressing Enter (empty string) selects the first match."""
        mock_render.return_value = True
        mock_input.return_value = ""
        result = quick_render("beta", root=qmd_tree, prompt=True)
        assert result is True
        mock_render.assert_called_once()
        assert mock_render.call_args[0][0].name == "beta.qmd"

    @patch("sdb.utils.quick_render.render_qmd")
    @patch("builtins.input")
    def test_prompt_select_by_number(
        self, mock_input: MagicMock, mock_render: MagicMock, qmd_tree: Path
    ) -> None:
        """Typing a valid number selects that match."""
        mock_render.return_value = True
        mock_input.return_value = "3"
        result = quick_render("beta", root=qmd_tree, prompt=True)
        assert result is True
        mock_render.assert_called_once()
        called_path = mock_render.call_args[0][0]
        assert called_path.stem != "beta"

    @patch("sdb.utils.quick_render.render_qmd")
    @patch("builtins.input")
    def test_prompt_select_all(
        self, mock_input: MagicMock, mock_render: MagicMock, qmd_tree: Path
    ) -> None:
        """Typing 'a' selects all matches."""
        mock_render.return_value = True
        mock_input.return_value = "a"
        result = quick_render("beta", root=qmd_tree, prompt=True)
        assert result is True
        assert mock_render.call_count == 6

    @patch("sdb.utils.quick_render.render_qmd")
    @patch("builtins.input")
    def test_prompt_cancel(
        self, mock_input: MagicMock, mock_render: MagicMock, qmd_tree: Path
    ) -> None:
        """Typing 'q' cancels without rendering."""
        mock_input.return_value = "q"
        result = quick_render("beta", root=qmd_tree, prompt=True)
        assert result is False
        mock_render.assert_not_called()

    @patch("sdb.utils.quick_render.render_qmd")
    @patch("builtins.input")
    def test_prompt_retry_on_invalid(
        self, mock_input: MagicMock, mock_render: MagicMock, qmd_tree: Path
    ) -> None:
        """Invalid input causes retry, then valid input succeeds."""
        mock_render.return_value = True
        mock_input.side_effect = ["99", "invalid", "1"]
        result = quick_render("beta", root=qmd_tree, prompt=True)
        assert result is True
        mock_render.assert_called_once()
        assert mock_render.call_args[0][0].name == "beta.qmd"

    # --- label (progress indicator) -----------------------------------------

    @patch("sdb.utils.quick_render.render_qmd")
    @patch("builtins.input")
    def test_label_in_prompt_header(
        self, mock_input: MagicMock, mock_render: MagicMock, qmd_tree: Path, capsys
    ) -> None:
        """When label is given, it appears in the prompt header."""
        mock_render.return_value = True
        mock_input.return_value = ""  # enter = first match
        result = quick_render("beta", root=qmd_tree, prompt=True, label="1/3")
        assert result is True
        captured = capsys.readouterr()
        assert "[1/3]" in captured.out

    @patch("sdb.utils.quick_render.render_qmd")
    @patch("builtins.input")
    def test_label_in_hint(
        self, mock_input: MagicMock, mock_render: MagicMock, qmd_tree: Path, capsys
    ) -> None:
        """When label is given, it appears in the selection hint."""
        mock_render.return_value = True
        mock_input.return_value = ""
        result = quick_render("beta", root=qmd_tree, prompt=True, label="2/2")
        assert result is True
        captured = capsys.readouterr()
        assert "[2/2]" in captured.out

    @patch("sdb.utils.quick_render.render_qmd")
    @patch("builtins.input")
    def test_label_omitted_when_none(
        self, mock_input: MagicMock, mock_render: MagicMock, qmd_tree: Path, capsys
    ) -> None:
        """When label is None, no bracket prefix is printed."""
        mock_render.return_value = True
        mock_input.return_value = ""
        result = quick_render("beta", root=qmd_tree, prompt=True, label=None)
        assert result is True
        captured = capsys.readouterr()
        assert "[None]" not in captured.out
        assert "Multiple files match" in captured.out

    @patch("sdb.utils.quick_render.render_qmd")
    def test_label_ignored_when_prompt_false(
        self, mock_render: MagicMock, qmd_tree: Path, capsys
    ) -> None:
        """Label has no effect when prompt is False (--all mode)."""
        mock_render.return_value = True
        result = quick_render("beta", root=qmd_tree, prompt=False, label="1/3")
        assert result is True
        captured = capsys.readouterr()
        assert "[1/3]" not in captured.out
        assert mock_render.call_count == 6


# ============================================================================
# resolve_and_render
# ============================================================================


class TestResolveAndRender:
    """Tests for the shared multi-pattern pipeline."""

    @patch("sdb.utils.quick_render.generate_metadata_for")
    @patch("sdb.utils.quick_render.render_qmd")
    def test_generates_metadata_for_selected_documents(
        self, mock_render: MagicMock, mock_metadata: MagicMock, qmd_tree: Path
    ) -> None:
        """The shared render and publish pipeline generates what it renders."""
        from sdb.utils.quick_render import resolve_and_render
        mock_render.return_value = True
        resolve_and_render(["report"], qmd_tree, prompt=False)
        mock_metadata.assert_called_once()
        paths, docs_root = mock_metadata.call_args[0]
        assert [p.name for p in paths] == ["report.qmd"]
        assert docs_root == qmd_tree

    @patch("sdb.utils.quick_render.render_qmd")
    def test_single_pattern_success(
        self, mock_render: MagicMock, qmd_tree: Path
    ) -> None:
        """Single pattern renders and returns success."""
        from sdb.utils.quick_render import resolve_and_render
        mock_render.return_value = True
        success, paths = resolve_and_render(
            ["report"], qmd_tree, prompt=False,
        )
        assert success is True
        assert len(paths) == 1
        assert paths[0].name == "report.qmd"

    @patch("sdb.utils.quick_render.generate_metadata_for")
    @patch("sdb.utils.quick_render.render_qmd")
    def test_metadata_failure_does_not_stop_the_render(
        self, mock_render: MagicMock, mock_metadata: MagicMock,
        qmd_tree: Path, caplog,
    ) -> None:
        """The shared pipeline reports the failure and renders anyway."""
        from sdb.utils.quick_render import resolve_and_render
        mock_metadata.side_effect = RuntimeError("boom")
        mock_render.return_value = True
        with caplog.at_level(logging.WARNING):
            success, paths = resolve_and_render(["report"], qmd_tree, prompt=False)
        assert success is True
        assert len(paths) == 1
        assert any("Metadata generation failed" in r.message for r in caplog.records)

    @patch("sdb.utils.quick_render.render_qmd")
    def test_no_match(self, mock_render: MagicMock, qmd_tree: Path) -> None:
        """No matches returns (False, [])."""
        from sdb.utils.quick_render import resolve_and_render
        mock_render.return_value = True
        success, paths = resolve_and_render(
            ["nonexistent"], qmd_tree, prompt=False,
        )
        assert success is False
        assert paths == []

    @patch("sdb.utils.quick_render.render_qmd")
    def test_partial_failure(
        self, mock_render: MagicMock, qmd_tree: Path
    ) -> None:
        """When one render fails, success is False but paths are returned."""
        from sdb.utils.quick_render import resolve_and_render
        mock_render.side_effect = [True, False]
        success, paths = resolve_and_render(
            ["report", "index"], qmd_tree, prompt=False,
        )
        assert success is False
        assert len(paths) == 2

    @patch("sdb.utils.quick_render.render_qmd")
    def test_a_short_name_that_selects_nothing_fails_the_run(
        self, mock_render: MagicMock, qmd_tree: Path, caplog
    ) -> None:
        """A short name that matched no document fails the run, and is named."""
        from sdb.utils.quick_render import resolve_and_render
        mock_render.return_value = True
        with caplog.at_level(logging.ERROR):
            success, paths = resolve_and_render(
                ["report", "nonexistent"], qmd_tree, prompt=False,
            )
        assert success is False
        assert [p.name for p in paths] == ["report.qmd"]
        assert "nonexistent" in caplog.text

    @patch("sdb.utils.quick_render.render_qmd")
    def test_multi_pattern_dedup_skip(
        self, mock_render: MagicMock, qmd_tree: Path
    ) -> None:
        """Duplicates prompt option 1: skip duplicates, keep unique."""
        from sdb.utils.quick_render import resolve_and_render
        mock_render.return_value = True
        with patch("builtins.input", return_value="1"):
            success, paths = resolve_and_render(
                # Both match "beta.qmd" (exact match for both)
                ["beta", "beta"], qmd_tree, prompt=True,
            )
        assert success is True
        assert len(paths) == 1  # deduped to 1 unique file

    @patch("sdb.utils.quick_render.render_qmd")
    def test_multi_pattern_dedup_keep_all(
        self, mock_render: MagicMock, qmd_tree: Path
    ) -> None:
        """Duplicates prompt option 2: keep all including duplicates."""
        from sdb.utils.quick_render import resolve_and_render
        mock_render.return_value = True
        with patch("builtins.input", return_value="2"):
            success, paths = resolve_and_render(
                ["beta", "beta"], qmd_tree, prompt=True,
            )
        assert success is True
        assert len(paths) == 1  # unique files, not render count

    @patch("sdb.utils.quick_render.render_qmd")
    def test_multi_pattern_dedup_cancel(
        self, mock_render: MagicMock, qmd_tree: Path
    ) -> None:
        """Duplicates prompt 'q': cancel, returns (False, [])."""
        from sdb.utils.quick_render import resolve_and_render
        mock_render.return_value = True
        with patch("builtins.input", return_value="q"):
            success, paths = resolve_and_render(
                ["beta", "beta"], qmd_tree, prompt=True,
            )
        assert success is False
        assert paths == []

    @patch("sdb.utils.quick_render.render_qmd")
    def test_multi_pattern_no_prompt(
        self, mock_render: MagicMock, qmd_tree: Path
    ) -> None:
        """With prompt=False, dedup prompt is skipped."""
        from sdb.utils.quick_render import resolve_and_render
        mock_render.return_value = True
        success, paths = resolve_and_render(
            ["beta"], qmd_tree, prompt=False,
        )
        assert success is True
        assert len(paths) >= 1


# ============================================================================
# article_artifacts / _collect_one
# ============================================================================


class TestArticleArtifacts:
    """Tests for article distribution collection."""

    def test_collect_one_copies_pdf(self, tmp_path: Path) -> None:
        """PDF file is copied into the publish folder."""
        from sdb.utils.quick_render import _collect_one
        qmd = tmp_path / "doc.qmd"
        qmd.write_text("---\n")
        pdf = tmp_path / "doc.pdf"
        pdf.write_text("%PDF-1.4")
        dest = tmp_path / "doc"
        dest.mkdir()
        copied = _collect_one(qmd, dest)
        assert (dest / "doc.pdf").exists()
        assert any("doc.pdf" in str(c) for c in copied)

    def test_collect_one_copies_tex(self, tmp_path: Path) -> None:
        """TeX file is copied when it exists."""
        from sdb.utils.quick_render import _collect_one
        qmd = tmp_path / "doc.qmd"
        qmd.write_text("---\n")
        pdf = tmp_path / "doc.pdf"
        pdf.write_text("%PDF")
        tex = tmp_path / "doc.tex"
        tex.write_text("\\documentclass")
        dest = tmp_path / "doc"
        dest.mkdir()
        _collect_one(qmd, dest)
        assert (dest / "doc.tex").exists()

    def test_collect_one_copies_dirs(self, tmp_path: Path) -> None:
        """{stem}_files/figure-pdf/ is copied recursively."""
        from sdb.utils.quick_render import _collect_one
        qmd = tmp_path / "doc.qmd"
        qmd.write_text("---\n")
        pdf = tmp_path / "doc.pdf"
        pdf.write_text("%PDF")
        figures = tmp_path / "doc_files" / "figure-pdf"
        figures.mkdir(parents=True)
        (figures / "fig1.pdf").write_text("fig")
        dest = tmp_path / "doc"
        dest.mkdir()
        _collect_one(qmd, dest)
        assert (dest / "doc_files" / "figure-pdf" / "fig1.pdf").exists()

    def test_collect_one_takes_only_the_files_tex_the_document_inputs(
        self, tmp_path: Path
    ) -> None:
        """_files carries the metadata tex this document inputs, and nothing else."""
        from sdb.utils.quick_render import _collect_one
        qmd = tmp_path / "doc.qmd"
        qmd.write_text(
            "---\n"
            "format:\n"
            "  pdf:\n"
            "    include-in-header:\n"
            "      text: |\n"
            "        \\IfFileExists{./_files/doc_metadata.tex}"
            "{\\input{./_files/doc_metadata.tex}}{}\n"
            "---\n",
            encoding="utf-8",
        )
        (tmp_path / "doc.pdf").write_text("%PDF")
        shared = tmp_path / "_files"
        shared.mkdir()
        (shared / "doc_metadata.tex").write_text(r"\newcommand{\version}{1}")
        (shared / "other_metadata.tex").write_text(r"\newcommand{\version}{2}")
        (shared / "style.css").write_text("css")
        dest = tmp_path / "doc"
        dest.mkdir()
        _collect_one(qmd, dest)
        assert (dest / "_files" / "doc_metadata.tex").exists()
        assert not (dest / "_files" / "other_metadata.tex").exists()
        assert not (dest / "_files" / "style.css").exists()

    def test_collect_one_replaces_an_earlier_files_entry(self, tmp_path: Path) -> None:
        """A name an earlier collection carried does not survive this one."""
        from sdb.utils.quick_render import _collect_one
        qmd = tmp_path / "doc.qmd"
        qmd.write_text(
            "---\nformat:\n  pdf:\n    include-in-header:\n      text: |\n"
            "        \\input{./_files/doc_metadata.tex}\n---\n",
            encoding="utf-8",
        )
        (tmp_path / "doc.pdf").write_text("%PDF")
        shared = tmp_path / "_files"
        shared.mkdir()
        (shared / "doc_metadata.tex").write_text(r"\newcommand{\version}{1}")
        dest = tmp_path / "doc"
        (dest / "_files").mkdir(parents=True)
        (dest / "_files" / "stale_metadata.tex").write_text("old")
        _collect_one(qmd, dest)
        assert (dest / "_files" / "doc_metadata.tex").exists()
        assert not (dest / "_files" / "stale_metadata.tex").exists()

    def test_collect_one_takes_the_signature_and_not_the_manifest_source(
        self, tmp_path: Path
    ) -> None:
        """The signature the stem names is assembled; the source it was signed
        from is not."""
        from sdb.utils.quick_render import _collect_one
        qmd = tmp_path / "doc.qmd"
        qmd.write_text("---\n", encoding="utf-8")
        (tmp_path / "doc.pdf").write_text("%PDF")
        (tmp_path / "doc.c2pa").write_text("manifest")
        (tmp_path / "doc.c2pa_identifier.svg").write_text("<svg/>")
        (tmp_path / "doc.c2pa_manifest.json").write_text("{}")
        (tmp_path / "other.c2pa").write_text("other")
        dest = tmp_path / "doc"
        dest.mkdir()
        _collect_one(qmd, dest)
        assert (dest / "doc.c2pa").exists()
        assert (dest / "doc.c2pa_identifier.svg").exists()
        assert not (dest / "doc.c2pa_manifest.json").exists()
        assert not (dest / "other.c2pa").exists()

    def test_article_artifacts_creates_folder(self, tmp_path: Path) -> None:
        """article_artifacts creates a folder alongside the QMD."""
        from sdb.utils.quick_render import article_artifacts
        qmd = tmp_path / "report.qmd"
        qmd.write_text("---\n")
        pdf = tmp_path / "report.pdf"
        pdf.write_text("%PDF")
        result = article_artifacts([qmd])
        assert result >= 1
        assert (tmp_path / "report" / "report.pdf").exists()

    def test_article_artifacts_honours_a_destination_root(self, tmp_path: Path) -> None:
        """A destination root places each distribution under its own stem there."""
        from sdb.utils.quick_render import article_artifacts
        qmd = tmp_path / "docs" / "report.qmd"
        qmd.parent.mkdir()
        qmd.write_text("---\n")
        (qmd.parent / "report.pdf").write_text("%PDF")
        dest_root = tmp_path / "dist"
        result = article_artifacts([qmd], dest_root)
        assert result >= 1
        assert (dest_root / "report" / "report.pdf").exists()
        assert not (qmd.parent / "report").exists()

    def test_no_artifacts_warns(self, tmp_path: Path) -> None:
        """article_artifacts warns when no artifacts are found."""
        from sdb.utils.quick_render import article_artifacts
        qmd = tmp_path / "orphan.qmd"
        qmd.write_text("---\n")
        result = article_artifacts([qmd])
        assert result == 0


class TestLoadExcludePatternsEdgeCases:
    """A build.yml the loader cannot read, where losing the engine's own
    patterns would be least visible."""

    def test_malformed_yaml(self, tmp_path: Path) -> None:
        """A malformed build.yml still excludes the build's folders."""
        from sdb.utils.quick_render import load_exclude_patterns
        build_yml = tmp_path / "build.yml"
        build_yml.write_text("exclude: [unclosed")
        assert load_exclude_patterns(build_yml) == _engine_exclude_patterns()

    def test_not_a_yaml_file(self, tmp_path: Path) -> None:
        """Content that is not YAML still excludes the build's folders."""
        from sdb.utils.quick_render import load_exclude_patterns
        build_yml = tmp_path / "build.yml"
        build_yml.write_bytes(b"\x00\x01\x02")
        assert load_exclude_patterns(build_yml) == _engine_exclude_patterns()
