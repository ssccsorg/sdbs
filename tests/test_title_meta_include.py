"""The title-meta include has to find the document it is rendered for.

Quarto gives a cell three variables and no single one of them holds the
document.  ``QUARTO_DOCUMENT_PATH`` is the document directory relative to the
project, ``QUARTO_PROJECT_DIR`` is the directory the render treats as the
project, and the directory a cell executes in is the document's own when the
render is given a single file, which is how a parallel website build renders.
Measured on Quarto 1.9.31: a document at ``sub/doc.qmd`` reported
``QUARTO_DOCUMENT_PATH=sub`` with ``QUARTO_PROJECT_DIR`` and the working
directory both at ``<project>/sub``, so the join of the first two landed on
``sub/sub/doc.qmd`` and the render failed with FileNotFoundError.

These tests run the template include's first block the way a render does, and
assert it resolves the document from a subdirectory and from the root.
"""

from __future__ import annotations

import json
import os
import re
import sys
import types
from pathlib import Path

import pytest

TEMPLATE = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "sdb"
    / "templates"
    / "advanced"
    / "_include"
    / "_title_meta_items.qmd"
)

DOCUMENT = "---\ntitle: probe\n---\n"


def _project(tmp_path: Path) -> Path:
    project = tmp_path / "project"
    (project / "sub").mkdir(parents=True)
    (project / "_quarto.yml").write_text("project:\n  type: website\n", encoding="utf-8")
    (project / "index.qmd").write_text(DOCUMENT, encoding="utf-8")
    (project / "sub" / "doc.qmd").write_text(DOCUMENT, encoding="utf-8")
    return project


def _run_include_block(
    monkeypatch: pytest.MonkeyPatch, directory: Path, seed: dict | None = None
) -> dict:
    text = TEMPLATE.read_text(encoding="utf-8")
    block = re.findall(r"```\{python\}(.*?)```", text, re.S)[0]
    monkeypatch.chdir(directory)
    namespace: dict = {"__name__": "__main__"}
    if seed:
        namespace.update(seed)
    exec(compile(block, str(TEMPLATE), "exec"), namespace)
    return namespace


def _environment(monkeypatch: pytest.MonkeyPatch, **values: str) -> None:
    for name, value in values.items():
        monkeypatch.setenv(name, value)


class TestTheIncludeLocatesItsDocument:
    def test_a_document_in_a_subdirectory(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        project = _project(tmp_path)
        document_dir = project / "sub"
        _environment(
            monkeypatch,
            QUARTO_PROJECT_DIR=str(document_dir),
            QUARTO_DOCUMENT_PATH="sub",
            QUARTO_DOCUMENT_FILE="doc.qmd",
        )

        namespace = _run_include_block(monkeypatch, document_dir)

        assert namespace["qmd_path"] == document_dir / "doc.qmd"

    def test_a_document_at_the_project_root(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        project = _project(tmp_path)
        _environment(
            monkeypatch,
            QUARTO_PROJECT_DIR=str(project),
            QUARTO_DOCUMENT_PATH=".",
            QUARTO_DOCUMENT_FILE="index.qmd",
        )

        namespace = _run_include_block(monkeypatch, project)

        assert namespace["qmd_path"] == project / "index.qmd"

    def test_a_render_that_runs_a_cell_in_the_project_directory(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A project render executes in the project, and the join must follow."""
        project = _project(tmp_path)
        _environment(
            monkeypatch,
            QUARTO_PROJECT_DIR=str(project),
            QUARTO_DOCUMENT_PATH="sub",
            QUARTO_DOCUMENT_FILE="doc.qmd",
        )

        namespace = _run_include_block(monkeypatch, project)

        assert namespace["qmd_path"] == project / "sub" / "doc.qmd"

    def test_the_title_meta_items_are_built_for_the_document(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        project = _project(tmp_path)
        document_dir = project / "sub"
        _environment(
            monkeypatch,
            QUARTO_PROJECT_DIR=str(document_dir),
            QUARTO_DOCUMENT_PATH="sub",
            QUARTO_DOCUMENT_FILE="doc.qmd",
        )

        namespace = _run_include_block(monkeypatch, document_dir)

        assert set(namespace["title_meta_items"]) == {"html", "pdf"}
        assert os.environ["QUARTO_DOCUMENT_FILE"] == "doc.qmd"


# ---------------------------------------------------------------------------
# The signature mark
# ---------------------------------------------------------------------------
SERIAL = "331741254184725552761002347532885476750882443869"


def _record(project: Path, *, signed: bool = True, serial: str = SERIAL) -> Path:
    """The record the pre-build sequence leaves beside a signed document."""
    path = project / "sub" / "_files" / "doc_provenance.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"signed": signed, "serial": serial, "source_sha256": "0" * 64}),
        encoding="utf-8",
    )
    return path


def _signed_items(
    monkeypatch: pytest.MonkeyPatch, project: Path, seed: dict | None = None
) -> dict:
    document_dir = project / "sub"
    _environment(
        monkeypatch,
        QUARTO_PROJECT_DIR=str(document_dir),
        QUARTO_DOCUMENT_PATH="sub",
        QUARTO_DOCUMENT_FILE="doc.qmd",
    )
    return _run_include_block(monkeypatch, document_dir, seed=seed)["title_meta_items"]


def _entries(items: dict, fmt: str) -> list[dict]:
    return [item for item in items[fmt] if item["title"] == "Signed"]


class TestTheSignatureMark:
    """The grid states what the build recorded, and nothing else."""

    def test_a_recorded_signature_is_marked_in_html(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        project = _project(tmp_path)
        _record(project)

        signed = _entries(_signed_items(monkeypatch, project), "html")

        assert len(signed) == 1
        assert signed[0]["content"] == "C2PA331741"
        assert signed[0]["link"] == "https://c2paviewer.com/"
        assert signed[0]["content_class"] == "bi bi-shield-check"

    def test_the_mark_hands_the_viewer_this_documents_pdf(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The manifest sits in the PDF, so the viewer is given that address."""
        project = _project(tmp_path)
        (project / "_quarto-website.yml").write_text(
            "website:\n  site-url: https://docs.example.org\n", encoding="utf-8"
        )
        _record(project)

        signed = _entries(_signed_items(monkeypatch, project), "html")

        assert signed[0]["link"] == (
            "https://c2paviewer.com/?url="
            "https%3A%2F%2Fdocs.example.org%2Fsub%2Fdoc.pdf"
        )

    def test_the_root_quarto_reports_supplies_the_site_url(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A single-file render runs in the document's directory, so the root
        has to come from QUARTO_PROJECT_ROOT. The nearer configuration is there
        to be chosen only by a run that ignores the root Quarto reported."""
        project = _project(tmp_path)
        (project / "_quarto-website.yml").write_text(
            "website:\n  site-url: https://docs.example.org\n", encoding="utf-8"
        )
        (project / "sub" / "_quarto.yml").write_text(
            "project:\n  type: website\n", encoding="utf-8"
        )
        (project / "sub" / "_quarto-website.yml").write_text(
            "website:\n  site-url: https://nested.example.org\n", encoding="utf-8"
        )
        _record(project)
        _environment(monkeypatch, QUARTO_PROJECT_ROOT=str(project))

        signed = _entries(_signed_items(monkeypatch, project), "html")

        assert signed[0]["link"] == (
            "https://c2paviewer.com/?url="
            "https%3A%2F%2Fdocs.example.org%2Fsub%2Fdoc.pdf"
        )

    def test_the_pdf_grid_does_not_restate_the_signature(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A PDF states it on the version mark, which the grid would duplicate."""
        project = _project(tmp_path)
        _record(project)

        items = _signed_items(monkeypatch, project)

        assert _entries(items, "html")
        assert _entries(items, "pdf") == []

    def test_a_document_without_a_record_is_not_marked(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        items = _signed_items(monkeypatch, _project(tmp_path))

        assert _entries(items, "html") == []
        assert _entries(items, "pdf") == []

    def test_a_record_that_states_no_signature_is_not_marked(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        project = _project(tmp_path)
        _record(project, signed=False)

        assert _entries(_signed_items(monkeypatch, project), "html") == []

    def test_an_unreadable_record_is_not_marked_and_does_not_raise(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        project = _project(tmp_path)
        path = project / "sub" / "_files" / "doc_provenance.json"
        path.parent.mkdir(parents=True)
        path.write_text("{", encoding="utf-8")

        assert _entries(_signed_items(monkeypatch, project), "html") == []

    def test_a_record_without_a_serial_states_the_scheme_only(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        project = _project(tmp_path)
        _record(project, serial="")

        signed = _entries(_signed_items(monkeypatch, project), "html")

        assert signed[0]["content"] == "C2PA"

    def test_a_serial_shorter_than_the_prefix_is_stated_whole(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        project = _project(tmp_path)
        _record(project, serial="99")

        signed = _entries(_signed_items(monkeypatch, project), "html")

        assert signed[0]["content"] == "C2PA99"

    def test_the_mark_is_appended_after_the_document_entries(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        project = _project(tmp_path)
        (project / "_quarto.yml").write_text(
            "project:\n  type: website\nformat:\n  html: default\n  pdf: default\n",
            encoding="utf-8",
        )
        _record(project)
        seed = {
            "title_meta_items": {
                "html": [{"title": "DOI", "link": "https://doi.org/x", "content": "DOI"}]
            }
        }

        items = _signed_items(monkeypatch, project, seed=seed)

        titles = [item["title"] for item in items["html"]]
        assert titles[0] == "DOI"
        assert titles[-1] == "Signed"
        assert "Other Formats" in titles

    def test_a_document_can_suppress_the_mark(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        project = _project(tmp_path)
        _record(project)

        items = _signed_items(
            monkeypatch, project, seed={"title_meta_items": {"signed": False}}
        )

        assert _entries(items, "html") == []

    def test_a_half_written_setting_does_not_publish_a_claim(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``signed:`` with no value is a setting that says nothing."""
        project = _project(tmp_path)
        _record(project)
        for value in (None, 0, ""):
            items = _signed_items(
                monkeypatch, project, seed={"title_meta_items": {"signed": value}}
            )
            assert _entries(items, "html") == [], value

    def test_a_document_can_point_the_mark_at_its_own_page(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        project = _project(tmp_path)
        _record(project)
        items = _signed_items(
            monkeypatch,
            project,
            seed={
                "title_meta_items": {
                    "signed": {"link": "https://example.org/verify", "content": "Verify"}
                }
            },
        )

        signed = _entries(items, "html")[0]
        assert signed["link"] == "https://example.org/verify"
        assert signed["content"] == "Verify"

    def test_a_document_that_declares_its_own_mark_is_not_doubled(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        project = _project(tmp_path)
        _record(project)
        items = _signed_items(
            monkeypatch,
            project,
            seed={
                "title_meta_items": {
                    "html": [{"title": "Signed", "link": "#", "content": "own"}]
                }
            },
        )

        signed = _entries(items, "html")
        assert len(signed) == 1
        assert signed[0]["content"] == "own"


class TestItComposesWithTheHeal:
    def test_the_healed_include_states_the_mark(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A document gains the include from the heal and the mark from the
        include, with no edit that states the mark anywhere.

        This is the arrangement the two mechanisms have to reach together: the
        resolver owns where the include sits, the include owns what the grid
        says, and neither rewrites the other.
        """
        from sdb.resolve import TitleMetaResolver

        project = _project(tmp_path)
        _record(project)
        include_dir = project / "_include"
        include_dir.mkdir()
        (include_dir / "_title_meta_items.qmd").write_text(
            TEMPLATE.read_text(encoding="utf-8"), encoding="utf-8"
        )
        document = project / "sub" / "doc.qmd"
        assert "{{< include" not in document.read_text(encoding="utf-8")

        TitleMetaResolver().resolve_all(project, project, dry_run=False, verbose=False)
        healed = document.read_text(encoding="utf-8")

        assert "{{< include" in healed
        assert "Signed" not in healed, "the mark belongs to the include, not the document"
        assert len(_entries(_signed_items(monkeypatch, project), "html")) == 1


# ---------------------------------------------------------------------------
# The grid's text
# ---------------------------------------------------------------------------
# The grid is written into two media, and each reads a different set of
# characters as syntax.  A file name carries an underscore, which HTML takes as
# text and LaTeX takes as a subscript, and the PDF build stopped on it.


def _grid_block(fmt: str) -> str:
    """The cell that renders the grid for one format."""
    marker = f"title_meta_items['{fmt}']"
    for block in re.findall(r"```\{python\}[^\n]*\n(.*?)```", TEMPLATE.read_text(encoding="utf-8"), re.S):
        if marker in block:
            return block
    raise AssertionError(f"the template carries no {fmt} grid cell")


def _render_grid(
    monkeypatch: pytest.MonkeyPatch, fmt: str, items: list[dict]
) -> str:
    """Run one grid cell against ``items`` and return what it displays.

    The cells import IPython, which a test run does not install, so the display
    functions are replaced by a recorder.  Nothing else about the cell is
    changed, which is what makes this the same code a render executes.
    """
    shown: list[str] = []
    display_module = types.ModuleType("IPython.display")
    display_module.HTML = lambda value: value
    display_module.Latex = lambda value: value
    display_module.display = shown.append
    package = types.ModuleType("IPython")
    package.display = display_module
    monkeypatch.setitem(sys.modules, "IPython", package)
    monkeypatch.setitem(sys.modules, "IPython.display", display_module)

    namespace = {"__name__": "__main__", "title_meta_items": {fmt: items}}
    exec(compile(_grid_block(fmt), str(TEMPLATE), "exec"), namespace)
    assert len(shown) == 1
    return shown[0]


def _entry(title: str, link: str, content: str) -> dict:
    return {"title": title, "link": link, "content": content}


class TestThePdfGridEscapesItsText:
    def test_a_file_name_reaches_the_page_escaped(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``tagma_bench.C`` in text mode is a missing-math error."""
        latex = _render_grid(
            monkeypatch,
            "pdf",
            [_entry("Benchmarks", "https://example.org/tagma_bench.C", "tagma_bench.C")],
        )

        assert r"\href{https://example.org/tagma_bench.C}{tagma\_bench.C}" in latex

    def test_a_title_is_escaped_too(self, monkeypatch: pytest.MonkeyPatch) -> None:
        latex = _render_grid(
            monkeypatch, "pdf", [_entry("Data & Methods", "https://example.org", "x")]
        )

        assert r"{\large Data \& Methods}" in latex

    def test_a_value_without_syntax_is_unchanged(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The escape is a no-op for the values documents already carry."""
        latex = _render_grid(
            monkeypatch, "pdf", [_entry("Code", "https://example.org", "ROOT fork")]
        )

        assert r"{\large Code}" in latex
        assert "ROOT fork" in latex

    def test_a_backslash_is_escaped_once(self, monkeypatch: pytest.MonkeyPatch) -> None:
        latex = _render_grid(
            monkeypatch, "pdf", [_entry("t", "https://example.org", "a\\b")]
        )

        assert r"\textbackslash{}b" in latex
        assert latex.count(r"\textbackslash{}") == 1

    def test_the_link_is_inserted_as_written(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """href reads its argument in a mode where these characters are text."""
        latex = _render_grid(
            monkeypatch,
            "pdf",
            [_entry("Benchmarks", "https://example.org/tagma_bench.C", "x")],
        )

        assert r"\href{https://example.org/tagma_bench.C}" in latex


class TestTheHtmlGridLeavesItsTextAlone:
    def test_a_file_name_is_not_escaped(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The PDF escape must not reach the page a reader sees."""
        markup = _render_grid(
            monkeypatch,
            "html",
            [_entry("Benchmarks", "https://example.org/tagma_bench.C", "tagma_bench.C")],
        )

        assert "> tagma_bench.C<" in markup
        assert r"\_" not in markup
