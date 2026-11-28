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

import os
import re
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
MANIFEST = '{"assertions": []}\n'


def _signed_project(
    tmp_path: Path,
    *,
    enabled: bool = True,
    manifest: bool = True,
    target: str = "sub-doc",
    build_yml: str | None = None,
    formats: str = "",
) -> Path:
    """A project whose target may be signed, and which may state a claim."""
    project = _project(tmp_path)
    if formats:
        (project / "_quarto.yml").write_text(
            "project:\n  type: website\nformat:\n" + formats, encoding="utf-8"
        )
    if build_yml is None:
        value = "true" if enabled else "false"
        build_yml = f"target_config:\n  {target}:\n    c2pa: {value}\n"
    if build_yml:
        (project / "build.yml").write_text(build_yml, encoding="utf-8")
    if manifest:
        (project / "sub" / "doc.c2pa_manifest.json").write_text(
            MANIFEST, encoding="utf-8"
        )
    return project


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
    def test_a_signed_target_is_marked_in_html(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        items = _signed_items(monkeypatch, _signed_project(tmp_path))

        signed = _entries(items, "html")
        assert len(signed) == 1
        assert signed[0]["content"] == "C2PA"
        assert signed[0]["link"] == "https://c2pa.org"
        assert signed[0]["content_class"] == "bi bi-patch-check-fill"

    def test_a_signed_target_is_marked_in_the_pdf(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The PDF grid has to carry the mark, or the artifact a reader
        downloads states nothing."""
        items = _signed_items(monkeypatch, _signed_project(tmp_path))

        assert len(_entries(items, "pdf")) == 1

    def test_a_target_that_is_not_signed_is_not_marked(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        items = _signed_items(monkeypatch, _signed_project(tmp_path, enabled=False))

        assert _entries(items, "html") == []
        assert _entries(items, "pdf") == []

    def test_no_manifest_means_no_mark(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The mark claims a signature, so the claim has to be stated somewhere."""
        items = _signed_items(monkeypatch, _signed_project(tmp_path, manifest=False))

        assert _entries(items, "html") == []

    def test_a_project_without_build_yml_is_not_marked(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        items = _signed_items(monkeypatch, _signed_project(tmp_path, build_yml=""))

        assert _entries(items, "html") == []

    def test_a_broken_build_yml_is_not_marked_and_does_not_raise(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        items = _signed_items(
            monkeypatch, _signed_project(tmp_path, build_yml="target_config: [\n")
        )

        assert _entries(items, "html") == []

    def test_a_target_config_that_is_not_a_mapping_is_not_marked(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A misconfigured build.yml must not stop the render."""
        items = _signed_items(
            monkeypatch, _signed_project(tmp_path, build_yml="target_config:\n  - doc\n")
        )

        assert _entries(items, "html") == []

    def test_a_build_yml_that_is_not_a_mapping_is_not_marked(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        items = _signed_items(
            monkeypatch, _signed_project(tmp_path, build_yml="- target_config\n")
        )

        assert _entries(items, "html") == []

    def test_the_mark_follows_a_target_name_built_from_the_path(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """build.yml keys a target by its path, not by its stem."""
        project = _signed_project(
            tmp_path,
            manifest=False,
            target="projects-nexus-whitepaper",
            build_yml=(
                "target_config:\n"
                "  projects-nexus-whitepaper:\n"
                "    c2pa: true\n"
                "  whitepaper:\n"
                "    c2pa: false\n"
            ),
        )
        document = project / "projects" / "nexus" / "whitepaper.qmd"
        document.parent.mkdir(parents=True)
        document.write_text(DOCUMENT, encoding="utf-8")
        (document.parent / "whitepaper.c2pa_manifest.json").write_text(
            MANIFEST, encoding="utf-8"
        )
        _environment(
            monkeypatch,
            QUARTO_PROJECT_DIR=str(project),
            QUARTO_DOCUMENT_PATH="projects/nexus",
            QUARTO_DOCUMENT_FILE="whitepaper.qmd",
        )

        items = _run_include_block(monkeypatch, project)["title_meta_items"]

        assert len(_entries(items, "html")) == 1

    def test_the_mark_is_appended_after_the_document_entries(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        project = _signed_project(tmp_path, formats="  html: default\n  pdf: default\n")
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
        items = _signed_items(
            monkeypatch, _signed_project(tmp_path), seed={"title_meta_items": {"signed": False}}
        )

        assert _entries(items, "html") == []

    def test_a_half_written_setting_does_not_publish_a_claim(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``signed:`` with no value is a setting that says nothing."""
        project = _signed_project(tmp_path)
        for value in (None, 0, ""):
            items = _signed_items(
                monkeypatch, project, seed={"title_meta_items": {"signed": value}}
            )
            assert _entries(items, "html") == [], value

    def test_a_document_can_point_the_mark_at_its_own_page(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        items = _signed_items(
            monkeypatch,
            _signed_project(tmp_path),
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
        items = _signed_items(
            monkeypatch,
            _signed_project(tmp_path),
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

        project = _signed_project(tmp_path)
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
