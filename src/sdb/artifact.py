from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import ConfigManager

logger = logging.getLogger(__name__)

# The claim generator c2patool records. It names the build that produced the
# claim, which is what a validator reports beside the signature.
CLAIM_GENERATOR = "sdb"

# The extension a build records a signature under. The signature lives inside
# the signed asset, so this names a binding rather than a file.
C2PA_BINDING_EXTENSION = "c2pa-signed"


@dataclass
class LinkedArtifactHandler:
    """Base class for linked artifact handlers."""

    name: str
    extensions: Dict[str, str] = field(default_factory=dict)
    config_key: str = ""

    def is_enabled(self, config: Dict[str, Any]) -> bool:
        """Check if this handler is enabled for the given config."""
        if not self.config_key:
            return True
        return bool(config.get(self.config_key, False))

    def get_extension(self, fmt: str) -> Optional[str]:
        """Return the linked file extension for the given primary format."""
        return self.extensions.get(fmt)

    # Artifacts beside the primary that a later run can find and reuse. A
    # handler that writes its work into the primary itself records a binding
    # instead, and a binding names no file to look for.
    writes_beside_primary: bool = True

    def generate(
        self,
        qmd_path: Path,
        fmt: str,
        primary_path: Path,
        docs_root: Path,
        config: Dict[str, Any],
        target_name: Optional[str] = None,
    ) -> Optional[Path]:
        """
        Generate the linked artifact file.
        Returns the path to the generated file, or None if generation failed.
        Subclasses should override this.

        Args:
            qmd_path: Path to the source QMD file
            fmt: Output format
            primary_path: Path to the primary output file
            docs_root: Root directory of documentation
            config: Target configuration
            target_name: Optional target name for artifact naming
        """
        return None


class C2PAArtifactHandler(LinkedArtifactHandler):
    """
    Sign the rendered document in place.

    The manifest store is embedded in the PDF rather than kept beside it, so the
    signature binds the document a reader opens. No sidecar is written: a
    detached manifest that nothing binds to the asset is the weaker claim, and a
    reader who has only the PDF would not see it.

    What the build records of the signature is a pointer to the signed file, so
    the binding extension is distinct from the sidecar's: it names a manifest
    this build wrote, never a ``.c2pa`` file a channel might also publish.
    """

    def __init__(self):
        super().__init__(
            name="c2pa",
            extensions={"pdf": C2PA_BINDING_EXTENSION, "beamer": C2PA_BINDING_EXTENSION},
            config_key="c2pa",
        )
        self.writes_beside_primary = False

    def generate(
        self,
        qmd_path: Path,
        fmt: str,
        primary_path: Path,
        docs_root: Path,
        config: Dict[str, Any],
        target_name: Optional[str] = None,
    ) -> Optional[Path]:
        """Sign ``primary_path`` and return it, or raise when signing cannot be done."""
        from sdb.utils.c2pa import (
            C2PAError,
            SigningConfig,
            load_assertions,
            resolve_tool,
            sign_asset,
        )

        manifest_path = qmd_path.parent / f"{qmd_path.stem}.c2pa_manifest.json"
        if not manifest_path.is_file():
            raise C2PAError(
                f"{qmd_path.name} has c2pa enabled but {manifest_path.name} is absent. "
                "A signed artifact states what was asserted about it."
            )

        if fmt not in ("pdf", "beamer"):
            raise C2PAError(
                f"{qmd_path.name} renders {fmt}, which c2patool cannot embed a "
                "manifest into. Enable c2pa on a target that renders a PDF."
            )

        config_obj = SigningConfig.from_env()
        if not config_obj.is_configured():
            raise C2PAError(
                f"{qmd_path.name} has c2pa enabled but no signing credential is set. "
                "Provide C2PA_SIGNER_PATH with C2PA_KEY and C2PA_CERT, or "
                "C2PA_SIGN_CERT and C2PA_PRIVATE_KEY. The built-in test "
                "certificate is not a signature anyone can trust."
            )

        tool = resolve_tool()
        assertions = load_assertions(manifest_path)
        signature = sign_asset(
            asset_path=primary_path,
            assertions=assertions,
            title=qmd_path.stem,
            tool=tool,
            config=config_obj,
            claim_generator=CLAIM_GENERATOR,
            source=_source_record(qmd_path, docs_root, primary_path),
        )

        logger.info(
            f"Signed {signature.path.name} ({signature.describe()}), "
            f"sha256 {signature.sha256[:16]}"
            + (f", timestamped {signature.timestamp}" if signature.timestamp else "")
        )
        # The signed document is the artifact, so the signature travels with it
        # and the recorded binding points at it rather than at a sidecar.
        return signature.path


def _source_record(qmd_path: Path, docs_root: Path, signed: Path) -> Dict[str, Any]:
    """What the signature says it was made from, in names a reader can resolve.

    The digest is over the source document's bytes, and it is the one the
    version mark states, so the mark's six-character segment is its prefix. The
    signature covers this value, so changing either the document or the claim
    breaks the manifest that carries it.
    """
    from sdb.utils.c2pa import file_digest

    try:
        source = str(qmd_path.relative_to(docs_root))
    except ValueError:
        source = qmd_path.name
    return {
        "path": source,
        "claim_generator": CLAIM_GENERATOR,
        "asset": signed.name,
        "sha256": file_digest(qmd_path),
    }


# Registry of linked artifact handlers
LINKED_ARTIFACT_HANDLERS: List[LinkedArtifactHandler] = [
    C2PAArtifactHandler(),
]


def get_linked_artifact_extensions(fmt: str, config: Dict[str, Any]) -> List[str]:
    """
    Return a list of linked artifact extensions for the given primary format.
    Only returns extensions for enabled handlers that write beside the primary.
    """
    result = []
    for handler in LINKED_ARTIFACT_HANDLERS:
        if handler.is_enabled(config) and handler.writes_beside_primary:
            ext = handler.get_extension(fmt)
            if ext:
                result.append(ext)
    return result


def get_signing_handlers(fmt: str, config: Dict[str, Any]) -> List["LinkedArtifactHandler"]:
    """The handlers that write their signature into the primary asset."""
    return [
        handler
        for handler in LINKED_ARTIFACT_HANDLERS
        if handler.is_enabled(config)
        and not handler.writes_beside_primary
        and handler.get_extension(fmt) is not None
    ]


def get_enabled_handlers(config: Dict[str, Any]) -> List[LinkedArtifactHandler]:
    """Return list of enabled handlers for the given config."""
    return [h for h in LINKED_ARTIFACT_HANDLERS if h.is_enabled(config)]


def get_cached_artifact_path(
    target_name: str,
    hash_str: str,
    fmt: str,
    cache_parent: Path,
    linked_ext: Optional[str] = None,
) -> Path:
    """
    Return the path to a cached artifact file for the given target, hash,
    and format.

    Parameters
    ----------
    cache_parent
        The directory the build cache lives in, which is where the command was
        run.  This mirrors :func:`sdb.build.cache_parent`.
    """
    ext = linked_ext if linked_ext else ConfigManager.format_to_extension(fmt)
    return ConfigManager.get_cache_base(cache_parent) / target_name / hash_str / f"{target_name}.{ext}"


def find_cached_artifact(
    target_name: str,
    hash_str: str,
    fmt: str,
    cache_parent: Path,
    linked_ext: Optional[str] = None,
) -> Optional[Path]:
    """
    Return the cached artifact path if it exists, otherwise None.
    If linked_ext is provided, looks for the linked artifact file.

    Parameters
    ----------
    cache_parent
        The directory the build ran from, under which the ``.sdbtmp_cache/``
        directory lives.
    """
    path = get_cached_artifact_path(target_name, hash_str, fmt, cache_parent, linked_ext=linked_ext)
    if path.exists():
        return path
    return None
