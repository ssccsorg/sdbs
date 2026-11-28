"""What a render's cache key covers.

A cached artifact is reused only when the key the build computes matches the key
the artifact was rendered under, so anything that changes the artifact has to be
in the key. Two inputs sit beside the document rather than in its include graph:
the generated metadata, which carries the version mark and the signature serial,
and the claim the signature is built from.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from sdb.hash import HashManager
from sdb.quarto import QuartoInspector


def _inspect(document: Path) -> dict:
    """The shape ``quarto inspect`` answers, for the document alone."""
    return {
        "fileInformation": {
            str(document.resolve()): {"includeMap": [], "codeCells": []}
        },
        "config": [],
        "configResources": [],
        "formats": {},
    }


@pytest.fixture
def document(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(QuartoInspector, "inspect", staticmethod(_inspect))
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


class TestClaimIsInTheKey:
    def test_a_claim_beside_the_document_is_hashed(
        self, document: Path
    ) -> None:
        claim = document.with_name(f"{document.stem}.c2pa_manifest.json")
        claim.write_text('{"assertions": [{"label": "a"}]}', encoding="utf-8")
        before = _key(document)

        claim.write_text('{"assertions": [{"label": "b"}]}', encoding="utf-8")

        assert _key(document) != before

    def test_a_document_without_a_claim_is_unaffected(
        self, document: Path
    ) -> None:
        before = _key(document)

        (document.parent / "other.c2pa_manifest.json").write_text(
            "{}", encoding="utf-8"
        )

        assert _key(document) == before


class TestGeneratedMetadataIsInTheKey:
    def test_the_metadata_the_document_inputs_is_hashed(
        self, document: Path
    ) -> None:
        metadata = document.parent / "_files" / "doc_metadata.tex"
        metadata.parent.mkdir()
        metadata.write_text("\\newcommand{\\version}{one}", encoding="utf-8")
        document.write_text(
            "---\ntitle: T\n---\n\n\\input{./_files/doc_metadata.tex}\n",
            encoding="utf-8",
        )
        before = _key(document)

        metadata.write_text("\\newcommand{\\version}{two}", encoding="utf-8")

        assert _key(document) != before
