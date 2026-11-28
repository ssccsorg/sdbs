"""The record a build leaves about the signature it puts on a document.

The render reads it for the mark and a deploy reads it to refuse a document the
build signed without a manifest, so it has to state the current decision and
stop existing when the decision changes.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

import sdb.provenance as provenance
from sdb.utils import c2pa

SERIAL = "331741254184725552761002347532885476750882443869"


@pytest.fixture(autouse=True)
def _signing_credential(monkeypatch: pytest.MonkeyPatch) -> None:
    """A target that signs is one whose credential is set. The tests that
    measure the missing credential take it away."""
    monkeypatch.setenv("C2PA_SIGNER_PATH", "/usr/bin/c2pa-signer")


def _project(
    tmp_path: Path, *, signed: bool = True, manifest: bool = True
) -> Path:
    root = tmp_path / "docs"
    root.mkdir()
    (root / "doc.qmd").write_text("---\ntitle: T\n---\n", encoding="utf-8")
    value = "true" if signed else "false"
    (root / "build.yml").write_text(
        f"target_config:\n  doc:\n    c2pa: {value}\n", encoding="utf-8"
    )
    if manifest:
        (root / "doc.c2pa_manifest.json").write_text("{}", encoding="utf-8")
    return root


class TestWriteRecord:
    def test_a_signed_document_is_recorded(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(c2pa, "credential_serial", lambda *a, **k: SERIAL)
        root = _project(tmp_path)

        written = provenance.write_record(root / "doc.qmd", root)

        assert written == root / "_files" / "doc_provenance.json"
        record = json.loads(written.read_text(encoding="utf-8"))
        assert record["signed"] is True
        assert record["serial"] == SERIAL
        assert record["document"] == "doc.qmd"
        assert record["source_sha256"] == hashlib.sha256(
            (root / "doc.qmd").read_bytes()
        ).hexdigest()

    def test_a_document_that_stops_being_signed_loses_its_record(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A claim must not outlive the configuration that made it."""
        monkeypatch.setattr(c2pa, "credential_serial", lambda *a, **k: SERIAL)
        root = _project(tmp_path)
        record = provenance.write_record(root / "doc.qmd", root)
        assert record is not None

        (root / "build.yml").write_text(
            "target_config:\n  doc:\n    c2pa: false\n", encoding="utf-8"
        )

        assert provenance.write_record(root / "doc.qmd", root) is None
        assert not record.exists()

    def test_an_unchanged_record_is_left_alone(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(c2pa, "credential_serial", lambda *a, **k: SERIAL)
        root = _project(tmp_path)
        record = provenance.write_record(root / "doc.qmd", root)
        first = record.stat().st_mtime_ns

        provenance.write_record(root / "doc.qmd", root)

        assert record.stat().st_mtime_ns == first

    def test_a_target_without_a_credential_is_not_recorded(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog
    ) -> None:
        """A mark states a signature, so it needs one that can be produced."""
        monkeypatch.delenv("C2PA_SIGNER_PATH")
        monkeypatch.delenv("C2PA_SIGN_CERT", raising=False)
        monkeypatch.delenv("C2PA_PRIVATE_KEY", raising=False)
        monkeypatch.setattr(c2pa, "credential_serial", lambda *a, **k: SERIAL)
        root = _project(tmp_path)

        with caplog.at_level("WARNING"):
            assert provenance.write_record(root / "doc.qmd", root) is None

        assert "no signing credential" in caplog.text
        assert not provenance.record_path(root / "doc.qmd").exists()

    def test_a_document_that_loses_its_credential_loses_its_record(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The record outlives neither the configuration nor the credential."""
        monkeypatch.setattr(c2pa, "credential_serial", lambda *a, **k: SERIAL)
        root = _project(tmp_path)
        record = provenance.write_record(root / "doc.qmd", root)
        assert record is not None

        monkeypatch.delenv("C2PA_SIGNER_PATH")

        assert provenance.write_record(root / "doc.qmd", root) is None
        assert not record.exists()

    def test_a_changed_serial_rewrites_the_record(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(c2pa, "credential_serial", lambda *a, **k: SERIAL)
        root = _project(tmp_path)
        record = provenance.write_record(root / "doc.qmd", root)

        monkeypatch.setattr(c2pa, "credential_serial", lambda *a, **k: "99")
        provenance.write_record(root / "doc.qmd", root)

        assert json.loads(record.read_text(encoding="utf-8"))["serial"] == "99"


class TestReadRecord:
    def test_a_missing_record_reads_as_empty(self, tmp_path: Path) -> None:
        assert provenance.read_record(tmp_path / "doc.qmd") == {}

    def test_an_unreadable_record_reads_as_empty(self, tmp_path: Path) -> None:
        path = provenance.record_path(tmp_path / "doc.qmd")
        path.parent.mkdir(parents=True)
        path.write_text("{", encoding="utf-8")

        assert provenance.read_record(tmp_path / "doc.qmd") == {}


class TestGenerateProvenance:
    def test_every_signed_document_is_recorded(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(c2pa, "credential_serial", lambda *a, **k: SERIAL)
        root = _project(tmp_path)
        (root / "plain.qmd").write_text("---\ntitle: P\n---\n", encoding="utf-8")

        assert provenance.generate_provenance(root) is True

        assert provenance.read_record(root / "doc.qmd")["signed"] is True
        assert provenance.read_record(root / "plain.qmd") == {}

    def test_an_excluded_document_is_not_recorded(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(c2pa, "credential_serial", lambda *a, **k: SERIAL)
        root = _project(tmp_path)
        (root / "build.yml").write_text(
            "target_config:\n  doc:\n    c2pa: true\nexclude:\n  - doc.qmd\n",
            encoding="utf-8",
        )

        provenance.generate_provenance(root)

        assert provenance.read_record(root / "doc.qmd") == {}


class TestTheVersionMarkWarning:
    """A signature a reader cannot see is worth naming at build time."""

    def _signed(self, tmp_path: Path, front: str) -> Path:
        root = _project(tmp_path)
        (root / "doc.qmd").write_text(front, encoding="utf-8")
        return root

    def test_a_signed_document_with_a_version_mark_is_quiet(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog
    ) -> None:
        monkeypatch.setattr(c2pa, "credential_serial", lambda *a, **k: SERIAL)
        root = self._signed(tmp_path, "---\ntitle: T\nversion-mark: true\n---\n")

        with caplog.at_level("WARNING"):
            provenance.generate_provenance(root)

        assert "version mark" not in caplog.text

    def test_a_signed_document_without_a_version_mark_is_named(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog
    ) -> None:
        monkeypatch.setattr(c2pa, "credential_serial", lambda *a, **k: SERIAL)
        root = self._signed(tmp_path, "---\ntitle: T\n---\n")

        with caplog.at_level("WARNING"):
            provenance.generate_provenance(root)

        assert "doc.qmd is signed and states no version mark" in caplog.text

    def test_the_mark_may_come_from_a_metadata_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog
    ) -> None:
        """A shared header states it once, so the document is not named."""
        monkeypatch.setattr(c2pa, "credential_serial", lambda *a, **k: SERIAL)
        root = self._signed(
            tmp_path,
            "---\ntitle: T\nmetadata-files:\n  - _include/shared.yml\n---\n",
        )
        (root / "_include").mkdir(exist_ok=True)
        (root / "_include" / "shared.yml").write_text(
            "version-mark: true\n", encoding="utf-8"
        )

        with caplog.at_level("WARNING"):
            provenance.generate_provenance(root)

        assert "version mark" not in caplog.text

    def test_an_unsigned_document_is_not_named(
        self, tmp_path: Path, caplog
    ) -> None:
        root = _project(tmp_path, signed=False)
        (root / "doc.qmd").write_text("---\ntitle: T\n---\n", encoding="utf-8")

        with caplog.at_level("WARNING"):
            provenance.generate_provenance(root)

        assert "version mark" not in caplog.text
