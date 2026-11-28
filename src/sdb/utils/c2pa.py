"""
C2PA claim signing for build artifacts.

The signature binds the document a reader receives, which is what the C2PA
specification means by a manifest. ``c2patool`` writes the manifest store into
the asset and reports the validation state of the result; that state is the
gate, so a signature that does not validate fails the build.

Credentials come from the environment, never from a file in the tree.
``C2PA_SIGNER_PATH`` passes a subprocess that signs claim bytes, which is the
arrangement c2pa recommends for anything beyond local development: key material
stays in the signer and out of the build environment and out of the tool.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

logger = logging.getLogger(__name__)

# PDF manifest writing landed in c2pa 0.92.0, and c2patool 0.29.0 is the first
# release that carries it. An older tool answers "type is unsupported" for every
# PDF, so the version is checked before any signing is attempted.
MIN_C2PATOOL = (0, 29, 0)

# The labels that make up a hard binding. c2patool writes the binding over the
# asset it signs; a manifest that restates one describes a different object, and
# the two compete.
HARD_BINDING_LABELS = {
    "c2pa.hash.data",
    "c2pa.hash.boxes",
    "c2pa.hash.collection.data",
    "c2pa.hash.bmff.v2",
    "c2pa.hash.bmff.v3",
}

# Fields c2patool reads to build a claim or to find a signature. A manifest
# definition carries assertions; the signing environment carries credentials.
RESERVED_MANIFEST_FIELDS = {"alg", "private_key", "sign_cert", "ta_url", "base_path"}

# The binding the build itself asserts, as the source an anchored document was
# derived from. Custom labels carry a vendor prefix, which is how a claim states
# something the C2PA vocabulary does not name.
BUILD_SOURCE_LABEL = "org.ssccs.build.source"

# A build started without the variables exported reads this file, so a local run
# signs with the identity the operator installed rather than failing. A variable
# already in the environment wins, and a host with no file signs nothing.
IDENTITY_FILE_NAME = "c2pa.env"
IDENTITY_KEYS = (
    "C2PA_SIGNER_PATH",
    "C2PA_SIGN_CERT",
    "C2PA_PRIVATE_KEY",
    "C2PA_KEY",
    "C2PA_CERT",
    "C2PA_TSA_URL",
    "C2PATOOL",
)


class C2PAError(RuntimeError):
    """Signing could not produce a validated manifest."""


def target_name(qmd_path: Path, root: Path) -> str:
    """The name ``build.yml`` keys this document's target by.

    Mirrors ``ConfigManager.discover_quarto_targets``: the path below the root,
    the extension dropped, the separators turned into dashes.
    """
    try:
        rel = Path(qmd_path).resolve().relative_to(Path(root).resolve())
    except ValueError:
        return ""
    parts = list(rel.parts)
    parts[-1] = Path(parts[-1]).stem
    name = "-".join(parts).lower()
    name = re.sub(r"[^a-z0-9_-]", "", name)
    return re.sub(r"-+", "-", name).strip("-")


def credential_configured(environ: Optional[Dict[str, str]] = None) -> bool:
    """Whether this environment holds a credential that can sign.

    A mark that states a signature is written only when a signature can be
    produced, so a build without a credential states the version and nothing
    more.
    """
    return SigningConfig.from_env(environ).is_configured()


def credential_serial(environ: Optional[Dict[str, str]] = None) -> str:
    """The signing certificate's serial number, as a verifier reports it.

    c2patool answers ``cert_serial_number`` in decimal and prints the chain with
    ``--certs``, so a value stated on the document can be compared against
    The certificate is the one named by ``C2PA_CERT``, or by ``C2PA_SIGN_CERT``
    when the inline credential is used, which is also where
    ``scripts/c2pa-signer`` finds it.

    Returns an empty string when the certificate cannot be read, so a mark
    states what something confirms rather than a number of its own.
    """
    env = os.environ if environ is None else environ
    path = (env.get("C2PA_CERT") or env.get("C2PA_SIGN_CERT") or "").strip()
    if not path or not Path(path).is_file():
        return ""
    return _serial_of(path)


@lru_cache(maxsize=8)
def _serial_of(path: str) -> str:
    openssl = shutil.which("openssl")
    if not openssl:
        return ""
    try:
        result = subprocess.run(
            [openssl, "x509", "-in", path, "-noout", "-serial"],
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return ""
    _, _, value = result.stdout.strip().partition("=")
    try:
        return str(int(value, 16))
    except ValueError:
        return ""


def declared_signed(qmd_path: Path, root: Path) -> bool:
    """Whether the configuration says this document's build signs it.

    Two conditions, both from tracked files: the target enables c2pa, and the
    manifest the claim is built from sits beside the document. The build fails
    when signing is enabled and that manifest is absent, so a document this
    answers yes for is one the build will not publish unsigned.
    """
    qmd_path = Path(qmd_path)
    if not (qmd_path.parent / f"{qmd_path.stem}.c2pa_manifest.json").is_file():
        return False
    build_yml = Path(root) / "build.yml"
    try:
        config = yaml.safe_load(build_yml.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return False
    if not isinstance(config, dict):
        return False
    targets = config.get("target_config")
    if not isinstance(targets, dict):
        return False
    entry = targets.get(target_name(qmd_path, root))
    return bool(isinstance(entry, dict) and entry.get("c2pa"))


def identity_file(environ: Optional[Dict[str, str]] = None) -> Path:
    """Where a host keeps the credential a build reads when none is exported."""
    env = os.environ if environ is None else environ
    base = env.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "sdbs" / IDENTITY_FILE_NAME


def load_user_identity(environ: Optional[Dict[str, str]] = None) -> Optional[Path]:
    """Fill the empty identity variables from the host's identity file.

    The file holds one ``NAME=value`` per line, with ``export`` and quotes
    allowed, so it can be sourced by a shell too. Only variables the
    environment left empty are set, and only the names a build reads are
    accepted, so a stray line cannot reach the build.
    """
    env = os.environ if environ is None else environ
    path = identity_file(env)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        entry = line.strip()
        if not entry or entry.startswith("#"):
            continue
        if entry.startswith("export "):
            entry = entry[len("export ") :].strip()
        name, separator, value = entry.partition("=")
        name = name.strip()
        if not separator or name not in IDENTITY_KEYS:
            continue
        env.setdefault(name, _expand(value.strip().strip("\"'"), env))
    return path


def _expand(value: str, env: Dict[str, str]) -> str:
    """Resolve the home directory a hand-written path is likely to use."""
    home = env.get("HOME") or str(Path.home())
    for prefix in ("${HOME}", "$HOME", "~"):
        if value == prefix:
            return home
        if value.startswith(prefix + "/"):
            return home + value[len(prefix) :]
    return value


@dataclass
class SigningConfig:
    """Where signing credentials come from, and how strictly to require them."""

    signer_path: Optional[str] = None
    sign_cert: Optional[str] = None
    private_key: Optional[str] = None
    alg: str = "es256"
    tsa_url: Optional[str] = None
    # Requiring a trust anchor is meaningful only once the deployment holds a
    # certificate that chains to one. Until then a validated signature from a
    # self-managed certificate is the strongest claim the build can make.
    require_trust: bool = False

    @classmethod
    def from_env(cls, environ: Optional[Dict[str, str]] = None) -> "SigningConfig":
        env = os.environ if environ is None else environ
        return cls(
            signer_path=env.get("C2PA_SIGNER_PATH") or None,
            sign_cert=env.get("C2PA_SIGN_CERT") or None,
            private_key=env.get("C2PA_PRIVATE_KEY") or None,
            alg=env.get("C2PA_ALG") or "es256",
            tsa_url=env.get("C2PA_TSA_URL") or None,
            require_trust=_truthy(env.get("C2PA_REQUIRE_TRUST")),
        )

    def is_configured(self) -> bool:
        return bool(self.signer_path or (self.sign_cert and self.private_key))


@dataclass
class Signature:
    """What signing an artifact produced, as a reader of the build would see it."""

    path: Path
    sha256: str
    issuer: str
    validation_state: str
    trusted: bool
    # The time a time stamp authority attested, when one was asked for.
    timestamp: str = ""

    def describe(self) -> str:
        trust = "trusted" if self.trusted else "not on a trust list"
        return f"{self.issuer or 'unknown issuer'}, {trust}"


def _truthy(value: Optional[str]) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def has_manifest(asset: Path, tool: Optional[str] = None) -> bool:
    """Whether *asset* carries a manifest store.

    Raises ``C2PAError`` when the tool is absent, because a claim that cannot be
    checked is the case a caller has to hear about rather than read as unsigned.
    """
    binary = tool or resolve_tool()
    result = subprocess.run(
        [binary, str(asset), "--info"], capture_output=True, text=True
    )
    if result.returncode != 0:
        return False
    return "No C2PA Manifests" not in (result.stdout + result.stderr)


def tool_version(tool: str) -> Optional[tuple]:
    """Return the ``c2patool`` version as a tuple, or None when it is unknown."""
    try:
        out = subprocess.run(
            [tool, "--version"], capture_output=True, text=True, check=True
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    for token in out.split():
        parts = token.strip().lstrip("v").split(".")
        if parts and parts[0].isdigit():
            try:
                return tuple(int(p) for p in parts if p.isdigit())
            except ValueError:
                return None
    return None


def resolve_tool(explicit: Optional[str] = None) -> str:
    """Locate ``c2patool`` and refuse a build whose version cannot write a PDF."""
    tool = explicit or os.environ.get("C2PATOOL") or shutil.which("c2patool")
    if not tool:
        raise C2PAError(
            "c2patool not found. Install it, or set C2PATOOL to the binary. "
            f"A build of {'.'.join(map(str, MIN_C2PATOOL))} or newer is required "
            "for PDF signing."
        )
    # A named path is reported as absent rather than as an unreadable version,
    # so a mistyped C2PATOOL says what is wrong with it.
    if not os.path.isfile(tool):
        raise C2PAError(
            f"no c2patool at {tool}. "
            f"{'.'.join(map(str, MIN_C2PATOOL))} or newer is required for PDF signing."
        )
    version = tool_version(tool)
    if version is None:
        raise C2PAError(f"could not read the version of {tool}")
    if version < MIN_C2PATOOL:
        raise C2PAError(
            f"c2patool {'.'.join(map(str, version))} at {tool} cannot sign a PDF. "
            f"{'.'.join(map(str, MIN_C2PATOOL))} added PDF manifest writing "
            "(c2pa 0.92.0); an older tool answers 'type is unsupported'."
        )
    return tool


def load_assertions(manifest_path: Path) -> List[Dict[str, Any]]:
    """Read the assertions a project declares, refusing signing fields and bindings."""
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise C2PAError(f"cannot read manifest {manifest_path}: {exc}") from exc

    if not isinstance(raw, dict):
        raise C2PAError(f"{manifest_path} must hold a JSON object")

    present = RESERVED_MANIFEST_FIELDS & raw.keys()
    if present:
        raise C2PAError(
            f"{manifest_path} carries {sorted(present)}, which belong to the "
            "signing environment rather than the document. Set them through "
            "C2PA_SIGNER_PATH or C2PA_SIGN_CERT/C2PA_PRIVATE_KEY."
        )

    assertions = raw.get("assertions")
    if not isinstance(assertions, list) or not assertions:
        raise C2PAError(f"{manifest_path} declares no assertions")

    for assertion in assertions:
        label = assertion.get("label", "") if isinstance(assertion, dict) else ""
        if label in HARD_BINDING_LABELS:
            raise C2PAError(
                f"{manifest_path} declares the hard binding {label}. c2patool "
                "writes the binding over the asset it signs, and a manifest that "
                "restates it describes a different object."
            )
    return assertions


def build_definition(
    title: str,
    assertions: List[Dict[str, Any]],
    claim_generator: str,
    source: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    declaration = list(assertions)
    if source:
        declaration.append({"label": BUILD_SOURCE_LABEL, "data": source})
    definition: Dict[str, Any] = {
        "claim_generator_info": [{"name": claim_generator}],
        "assertions": declaration,
    }
    if title:
        definition["title"] = title
    return definition


def signing_definition(
    config: SigningConfig,
    title: str,
    assertions: List[Dict[str, Any]],
    claim_generator: str,
    source: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """The definition the tool signs, with the credential that signs it.

    A signer program receives the claim bytes, so its key never appears in this
    file. The inline form names the certificate, the key, and the algorithm
    here, which the tool reads from the definition. Without them it signs with
    its built-in test certificate, a claim no deployment made.
    """
    definition = build_definition(title, assertions, claim_generator, source)
    if not config.signer_path:
        definition["sign_cert"] = config.sign_cert
        definition["private_key"] = config.private_key
        definition["alg"] = config.alg
    return definition


def sign_asset(
    asset_path: Path,
    assertions: List[Dict[str, Any]],
    title: str,
    tool: str,
    config: SigningConfig,
    claim_generator: str,
    source: Optional[Dict[str, Any]] = None,
) -> Signature:
    """
    Sign ``asset_path`` in place and return the signature it now carries.

    The signed copy is built beside the asset and moved over it only after it
    validates, so a failed run leaves the unsigned document untouched rather
    than a half-signed one.
    """
    definition = signing_definition(config, title, assertions, claim_generator, source)

    with tempfile.TemporaryDirectory(prefix="sdb-c2pa-") as tmp:
        definition_path = Path(tmp) / "manifest.json"
        definition_path.write_text(json.dumps(definition, indent=2), encoding="utf-8")

        signed = Path(tmp) / "signed" / asset_path.name
        signed.parent.mkdir(parents=True, exist_ok=True)

        cmd = [tool, str(asset_path), "-m", str(definition_path), "-o", str(signed)]
        cmd.extend(_signer_args(config))

        env = dict(os.environ)
        result = subprocess.run(cmd, capture_output=True, text=True, env=env)
        if result.returncode != 0:
            raise C2PAError(
                f"c2patool failed on {asset_path.name}: "
                f"{(result.stderr or result.stdout).strip()}"
            )
        if not signed.is_file():
            raise C2PAError(f"c2patool wrote no signed copy of {asset_path.name}")

        report = _validate(tool, signed, asset_path.name, config)
        _replace_with(signed, asset_path)

    return Signature(
        path=asset_path,
        sha256=file_digest(asset_path),
        issuer=report["issuer"],
        validation_state=report["validation_state"],
        trusted=report["trusted"],
        timestamp=report["timestamp"],
    )


def _replace_with(source: Path, target: Path) -> None:
    """Move *source* over *target* without exposing a partly written target.

    The signed copy is built under the system temporary directory, which may be
    another filesystem, so a plain move would truncate the target before the
    copy finished. The copy lands beside the target and is renamed into place,
    so the document a reader opens is either the old one or the signed one.
    """
    temporary = target.with_name(f".{target.name}.signed")
    try:
        shutil.copy2(source, temporary)
        os.replace(temporary, target)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _signer_args(config: SigningConfig) -> List[str]:
    # c2patool has no flag for a time stamp authority: the signer asks for one,
    # so C2PA_TSA_URL reaches the signer through the environment it inherits and
    # is answered in its --signer-info. _validate refuses a claim of one that
    # the manifest does not carry, so a signer that ignores it cannot pass
    # silently.
    args: List[str] = []
    if config.signer_path:
        args.extend(["--signer-path", config.signer_path])
    return args


def _validate(tool: str, asset: Path, name: str, config: SigningConfig) -> Dict[str, Any]:
    """Read the manifest back and hold the signature to the states it must reach."""
    result = subprocess.run([tool, str(asset)], capture_output=True, text=True)
    if result.returncode != 0:
        raise C2PAError(f"c2patool could not read {name}: {result.stderr.strip()}")

    try:
        report = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise C2PAError(f"c2patool returned no readable report for {name}") from exc

    state = report.get("validation_state")
    results = report.get("validation_results", {}).get("activeManifest", {})
    failures = [code.get("code") for code in results.get("failure", [])]
    successes = [code.get("code") for code in results.get("success", [])]

    # An untrusted credential is the one finding a self-managed certificate is
    # expected to produce. It is reported, and refused only when the deployment
    # asks for a trust anchor it actually holds.
    blocking = [c for c in failures if c != "signingCredential.untrusted"]
    if blocking:
        raise C2PAError(
            f"{name} does not validate: {', '.join(str(c) for c in blocking)}"
        )
    if config.require_trust and "signingCredential.untrusted" in failures:
        raise C2PAError(
            f"{name} is signed, but its credential is not on a trust list. "
            "C2PA_REQUIRE_TRUST is set, so this build requires a certificate that "
            "chains to a C2PA trust anchor."
        )
    # A time stamp outlives the certificate, which is the point of asking for
    # one. A signer that ignored the request leaves a claim that expires with the
    # certificate, so it is refused here rather than reported as signed.
    if config.tsa_url and "timeStamp.validated" not in successes:
        raise C2PAError(
            f"{name} carries no validated time stamp, but C2PA_TSA_URL is set to "
            f"{config.tsa_url}. The signer answers a time stamp authority in its "
            "--signer-info; a signer that does not must be given one."
        )
    if state not in {"Valid", "Trusted"}:
        raise C2PAError(f"{name} reported {state} with no failure recorded")

    issuer = ""
    timestamp = ""
    manifests = report.get("manifests") or {}
    if manifests:
        info = next(iter(manifests.values())).get("signature_info") or {}
        issuer = info.get("issuer", "")
        timestamp = info.get("time", "") or ""

    return {
        "validation_state": state,
        "trusted": "signingCredential.untrusted" not in failures,
        "failures": failures,
        "issuer": issuer,
        "timestamp": timestamp,
    }
