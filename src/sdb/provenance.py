"""What a build records about the signature it puts on a document.

The record is the one place that says whether a document's target is signed,
which certificate serial a verifier will report for it, and which bytes of
source the signature was made from. The render reads it to state the mark, and
a deploy reads it to refuse a document the build signed without a manifest.

It lives beside the generated metadata under ``_files/``, so it shares the
lifecycle of that output: written by the pre-build sequence, ignored by git,
and regenerated when the configuration or the source changes.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, Optional

import yaml

from .utils import c2pa
from .utils.metadata import (
    front_matter_text,
    iter_documents,
    load_metadata_policy,
    resolve_metadata_files,
)

logger = logging.getLogger(__name__)

RECORD_SUFFIX = "_provenance.json"


def record_path(document: Path) -> Path:
    """Where the build records what it asserts about *document*."""
    return document.parent / "_files" / f"{document.stem}{RECORD_SUFFIX}"


def read_record(document: Path) -> Dict[str, Any]:
    """The record beside *document*, or an empty mapping when there is none."""
    try:
        record = json.loads(record_path(document).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return record if isinstance(record, dict) else {}


def write_record(document: Path, root: Path) -> Optional[Path]:
    """Record the signature this build will put on *document*, when there is one.

    A target that stops asking for a signature loses its record, so a claim
    cannot outlive the configuration that made it. The serial is the decimal
    value a C2PA verifier reports as ``cert_serial_number``, which is what a
    reader compares the mark against.
    """
    target = record_path(document)
    if not c2pa.declared_signed(document, root):
        target.unlink(missing_ok=True)
        return None
    if not c2pa.credential_configured():
        target.unlink(missing_ok=True)
        logger.warning(
            "Provenance: %s is configured to sign, but no signing credential "
            "is set, so no mark is recorded and the build cannot produce the "
            "signature",
            _display(document, root),
        )
        return None
    record = {
        "signed": True,
        "serial": c2pa.credential_serial(),
        "source_sha256": hashlib.sha256(document.read_bytes()).hexdigest(),
        "document": _display(document, root),
    }
    if read_record(document) == record:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, target)
    return target


def generate_provenance(docs_root: Path) -> bool:
    """Write the record of every document whose target is signed.

    Runs in the pre-build sequence, before the render that reads the record. A
    signed document that states no version mark is named, because its PDF then
    carries the manifest and nothing a reader can see.
    """
    root = docs_root.resolve()
    policy = load_metadata_policy(root)
    written = 0
    for document in iter_documents(root):
        try:
            if not write_record(document, root):
                continue
            written += 1
            if not _version_mark_declared(document, policy):
                logger.warning(
                    "Provenance: %s is signed and states no version mark, so its "
                    "PDF carries the signature without saying so",
                    _display(document, root),
                )
        except OSError as exc:
            logger.warning(
                "Provenance: could not record %s: %s",
                _display(document, root),
                exc,
            )
    if written:
        logger.info("Provenance: recorded %d signed document(s)", written)
    return True


def _version_mark_declared(document: Path, policy: Any) -> bool:
    """Whether the document's merged metadata turns the version mark on."""
    try:
        text = document.read_text(encoding="utf-8")
    except OSError:
        return False
    try:
        front = yaml.safe_load(front_matter_text(text)) or {}
    except yaml.YAMLError:
        return False
    if not isinstance(front, dict):
        return False
    merged, _ = resolve_metadata_files(front, document, policy)
    return bool(merged.get("version-mark"))


def _display(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)
