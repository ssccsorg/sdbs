"""What a render's cache key covers.

The key is a function of the source, so two runs over the same content produce
the same key and an unchanged document always reaches its cache. Outputs are
not inputs: the generated metadata states a build time, a render date, and the
signing certificate's serial, none of which the source determines.
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

import pytest

from sdb.hash import HashManager
from sdb.quarto import QuartoInspector


def _inspect_with(
    metadata_files: Iterable[str] = (),
) -> object:
    """``quarto inspect`` for a document that declares *metadata_files*."""

    def inspect(document: Path) -> dict:
        return {
            "fileInformation": {
                str(document.resolve()): {"includeMap": [], "codeCells": []}
            },
            "config": [],
            "configResources": [],
            "formats": {"pdf": {"pandoc": {"metadata-files": list(metadata_files)}}},
        }

    return staticmethod(inspect)


@pytest.fixture
def document(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(QuartoInspector, "inspect", _inspect_with())
    path = tmp_path / "doc.qmd"
    path.write_text("---\ntitle: T\n---\n", encoding="utf-8")
    return path


def _key(document: Path) -> str:
    # Both are cached in-process, and a build computes one key per process.
    HashManager.compute_file_hash.cache_clear()
    HashManager.compute_quarto_file_hash_with_deps.cache_clear()
    return HashManager.compute_quarto_file_hash_with_deps(
        document, document.parent
    )


class TestSourceIsInTheKey:
    @staticmethod
    def _claim(document: Path, *, signed: bool = True) -> Path:
        (document.parent / "build.yml").write_text(
            f"target_config:\n  doc:\n    c2pa: {'true' if signed else 'false'}\n",
            encoding="utf-8",
        )
        claim = document.with_name(f"{document.stem}.c2pa_manifest.json")
        claim.write_text('{"assertions": []}', encoding="utf-8")
        return claim

    def test_a_claim_beside_a_signed_document_is_hashed(
        self, document: Path
    ) -> None:
        claim = self._claim(document)
        before = _key(document)

        claim.write_text('{"assertions": [{"label": "b"}]}', encoding="utf-8")

        assert _key(document) != before

    def test_a_claim_beside_an_unsigned_document_is_not(
        self, document: Path
    ) -> None:
        """A manifest cannot decide when a document signing never touches renders."""
        claim = self._claim(document, signed=False)
        before = _key(document)

        claim.write_text('{"assertions": [{"label": "b"}]}', encoding="utf-8")

        assert _key(document) == before

    def test_another_documents_claim_is_not(self, document: Path) -> None:
        self._claim(document)
        before = _key(document)

        (document.parent / "other.c2pa_manifest.json").write_text(
            "{}", encoding="utf-8"
        )

        assert _key(document) == before

    def test_a_metadata_input_is_hashed(
        self, document: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        author = document.parent / "_include" / "author.yml"
        author.parent.mkdir()
        author.write_text("author: one\n", encoding="utf-8")
        monkeypatch.setattr(
            QuartoInspector, "inspect", _inspect_with(["_include/author.yml"])
        )
        before = _key(document)

        author.write_text("author: two\n", encoding="utf-8")

        assert _key(document) != before


class TestOutputsAreNotInTheKey:
    """A generated value that the source does not determine cannot move the key."""

    def test_the_generated_metadata_is_not_hashed(self, document: Path) -> None:
        metadata = document.parent / "_files" / "doc_metadata.tex"
        metadata.parent.mkdir()
        metadata.write_text("\\newcommand{\\version}{one}\n", encoding="utf-8")
        document.write_text(
            "---\ntitle: T\n---\n\n\\input{./_files/doc_metadata.tex}\n",
            encoding="utf-8",
        )
        before = _key(document)

        metadata.write_text(
            "\\newcommand{\\version}{two-C2PA998877}\n"
            "\\newcommand{\\timestamp}{2026-11-29 09:30:00}\n",
            encoding="utf-8",
        )

        assert _key(document) == before
