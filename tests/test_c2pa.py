"""The C2PA signing gate: version, credential, assertion, and validation rules."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from sdb.artifact import (
    C2PA_BINDING_EXTENSION,
    C2PAArtifactHandler,
    get_linked_artifact_extensions,
    get_signing_handlers,
)
from sdb.utils import c2pa


def _tool(tmp_path: Path, version: str) -> Path:
    """A stand-in c2patool that reports *version* and nothing else."""
    script = tmp_path / "c2patool"
    script.write_text(
        "#!/bin/sh\n"
        f'if [ "$1" = "--version" ]; then echo "c2patool {version}"; exit 0; fi\n'
        "exit 1\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def _manifest(tmp_path: Path, payload: dict) -> Path:
    path = tmp_path / "doc.c2pa_manifest.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


class TestToolVersion:
    def test_a_tool_before_pdf_writing_is_refused(self, tmp_path: Path) -> None:
        """0.26.32 answers 'type is unsupported' for every PDF."""
        tool = _tool(tmp_path, "0.26.32")
        with pytest.raises(c2pa.C2PAError) as exc:
            c2pa.resolve_tool(str(tool))
        assert "0.92.0" in str(exc.value)

    def test_the_first_release_that_writes_a_pdf_passes(self, tmp_path: Path) -> None:
        tool = _tool(tmp_path, "0.29.0")
        assert c2pa.resolve_tool(str(tool)) == str(tool)

    def test_a_later_release_passes(self, tmp_path: Path) -> None:
        tool = _tool(tmp_path, "0.31.4")
        assert c2pa.resolve_tool(str(tool)) == str(tool)

    def test_a_missing_tool_names_the_version_it_needs(self, tmp_path: Path) -> None:
        with pytest.raises(c2pa.C2PAError) as exc:
            c2pa.resolve_tool(str(tmp_path / "absent"))
        assert "0.29.0" in str(exc.value)

    def test_a_binary_that_cannot_report_a_version_is_refused(
        self, tmp_path: Path
    ) -> None:
        script = tmp_path / "c2patool"
        script.write_text("#!/bin/sh\nexit 3\n", encoding="utf-8")
        script.chmod(0o755)
        with pytest.raises(c2pa.C2PAError):
            c2pa.resolve_tool(str(script))


class TestSigningConfig:
    def test_a_signer_path_alone_configures_signing(self) -> None:
        config = c2pa.SigningConfig.from_env({"C2PA_SIGNER_PATH": "/usr/local/bin/signer"})
        assert config.is_configured()

    def test_a_certificate_and_key_configure_signing(self) -> None:
        config = c2pa.SigningConfig.from_env(
            {"C2PA_SIGN_CERT": "/c.pem", "C2PA_PRIVATE_KEY": "/k.pem"}
        )
        assert config.is_configured()

    def test_half_a_credential_is_not_a_credential(self) -> None:
        config = c2pa.SigningConfig.from_env({"C2PA_SIGN_CERT": "/c.pem"})
        assert not config.is_configured()

    def test_an_empty_environment_configures_nothing(self) -> None:
        assert not c2pa.SigningConfig.from_env({}).is_configured()

    def test_trust_is_only_required_when_asked(self) -> None:
        assert not c2pa.SigningConfig.from_env({}).require_trust
        assert c2pa.SigningConfig.from_env({"C2PA_REQUIRE_TRUST": "yes"}).require_trust


class TestAssertions:
    @staticmethod
    def _good() -> dict:
        return {
            "assertions": [
                {
                    "label": "c2pa.actions.v2",
                    "data": {
                        "actions": [
                            {
                                "action": "c2pa.created",
                                "digitalSourceType": "http://cv.iptc.org/newscodes/digitalsourcetype/digitalCapture",
                            }
                        ]
                    },
                }
            ]
        }

    def test_a_declared_assertion_is_read(self, tmp_path: Path) -> None:
        path = _manifest(tmp_path, self._good())
        assertions = c2pa.load_assertions(path)
        assert assertions[0]["label"] == "c2pa.actions.v2"

    @pytest.mark.parametrize(
        "field", ["private_key", "sign_cert", "alg", "ta_url", "base_path"]
    )
    def test_a_credential_in_the_manifest_is_refused(
        self, tmp_path: Path, field: str
    ) -> None:
        """A key committed beside a document is a key published."""
        payload = self._good()
        payload[field] = "value"
        with pytest.raises(c2pa.C2PAError) as exc:
            c2pa.load_assertions(_manifest(tmp_path, payload))
        assert field in str(exc.value)

    @pytest.mark.parametrize(
        "label", ["c2pa.hash.data", "c2pa.hash.bmff.v2", "c2pa.hash.boxes"]
    )
    def test_a_restated_hard_binding_is_refused(
        self, tmp_path: Path, label: str
    ) -> None:
        payload = self._good()
        payload["assertions"].append({"label": label, "data": {}})
        with pytest.raises(c2pa.C2PAError) as exc:
            c2pa.load_assertions(_manifest(tmp_path, payload))
        assert label in str(exc.value)

    def test_a_manifest_without_assertions_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(c2pa.C2PAError):
            c2pa.load_assertions(_manifest(tmp_path, {"assertions": []}))

    def test_unreadable_json_is_refused(self, tmp_path: Path) -> None:
        path = tmp_path / "doc.c2pa_manifest.json"
        path.write_text("{", encoding="utf-8")
        with pytest.raises(c2pa.C2PAError):
            c2pa.load_assertions(path)


class TestBuildDefinition:
    def test_the_source_record_is_an_assertion_beside_the_declared_ones(self) -> None:
        definition = c2pa.build_definition(
            "doc", [{"label": "a", "data": {}}], "sdb", {"path": "doc.qmd"}
        )
        labels = [assertion["label"] for assertion in definition["assertions"]]
        assert labels == ["a", c2pa.BUILD_SOURCE_LABEL]

    def test_no_source_record_leaves_the_declared_assertions_alone(self) -> None:
        definition = c2pa.build_definition("doc", [{"label": "a", "data": {}}], "sdb")
        assert [a["label"] for a in definition["assertions"]] == ["a"]


class TestValidation:
    @staticmethod
    def _report(
        tmp_path: Path,
        state: str,
        failures: list[str],
        successes: list[str] | None = None,
        time: str | None = None,
    ) -> Path:
        info = {"issuer": "SSCCS.org"}
        if time:
            info["time"] = time
        body = json.dumps(
            {
                "validation_state": state,
                "validation_results": {
                    "activeManifest": {
                        "failure": [{"code": c} for c in failures],
                        "success": [{"code": c} for c in (successes or [])],
                    }
                },
                "manifests": {"urn:c2pa:x": {"signature_info": info}},
            }
        )
        script = tmp_path / "c2patool"
        script.write_text(f"#!/bin/sh\ncat <<'REPORT'\n{body}\nREPORT\n", encoding="utf-8")
        script.chmod(0o755)
        return script

    def test_a_clean_validation_is_trusted(self, tmp_path: Path) -> None:
        tool = self._report(tmp_path, "Trusted", [])
        report = c2pa._validate(tool, tmp_path / "a.pdf", "a.pdf", c2pa.SigningConfig())
        assert report["trusted"] is True
        assert report["issuer"] == "SSCCS.org"

    def test_an_untrusted_credential_is_reported_rather_than_failed(
        self, tmp_path: Path
    ) -> None:
        """A self-managed certificate is the arrangement the build documents."""
        tool = self._report(tmp_path, "Valid", ["signingCredential.untrusted"])
        report = c2pa._validate(tool, tmp_path / "a.pdf", "a.pdf", c2pa.SigningConfig())
        assert report["trusted"] is False
        assert report["validation_state"] == "Valid"

    def test_an_untrusted_credential_fails_when_trust_is_required(
        self, tmp_path: Path
    ) -> None:
        tool = self._report(tmp_path, "Valid", ["signingCredential.untrusted"])
        config = c2pa.SigningConfig(require_trust=True)
        with pytest.raises(c2pa.C2PAError) as exc:
            c2pa._validate(tool, tmp_path / "a.pdf", "a.pdf", config)
        assert "trust anchor" in str(exc.value)

    def test_a_content_mismatch_fails(self, tmp_path: Path) -> None:
        """The hard binding is the claim; a document that changed lost it."""
        tool = self._report(tmp_path, "Invalid", ["assertion.dataHash.mismatch"])
        with pytest.raises(c2pa.C2PAError) as exc:
            c2pa._validate(tool, tmp_path / "a.pdf", "a.pdf", c2pa.SigningConfig())
        assert "assertion.dataHash.mismatch" in str(exc.value)

    def test_an_invalid_state_without_a_recorded_failure_is_refused(
        self, tmp_path: Path
    ) -> None:
        tool = self._report(tmp_path, "Invalid", [])
        with pytest.raises(c2pa.C2PAError):
            c2pa._validate(tool, tmp_path / "a.pdf", "a.pdf", c2pa.SigningConfig())

    def test_the_time_stamp_is_reported(self, tmp_path: Path) -> None:
        tool = self._report(
            tmp_path,
            "Valid",
            ["signingCredential.untrusted"],
            successes=["timeStamp.validated"],
            time="2026-11-28T01:53:32+00:00",
        )
        config = c2pa.SigningConfig(tsa_url="http://timestamp.digicert.com")

        report = c2pa._validate(tool, tmp_path / "a.pdf", "a.pdf", config)

        assert report["timestamp"] == "2026-11-28T01:53:32+00:00"

    def test_a_requested_time_stamp_that_is_absent_fails(
        self, tmp_path: Path
    ) -> None:
        """A signer that ignored the request leaves a claim that expires with
        its certificate, so it must not pass as signed."""
        tool = self._report(tmp_path, "Valid", ["signingCredential.untrusted"])
        config = c2pa.SigningConfig(tsa_url="http://timestamp.digicert.com")

        with pytest.raises(c2pa.C2PAError) as exc:
            c2pa._validate(tool, tmp_path / "a.pdf", "a.pdf", config)
        assert "time stamp" in str(exc.value)

    def test_no_time_stamp_is_required_when_none_is_configured(
        self, tmp_path: Path
    ) -> None:
        tool = self._report(tmp_path, "Valid", ["signingCredential.untrusted"])

        report = c2pa._validate(tool, tmp_path / "a.pdf", "a.pdf", c2pa.SigningConfig())

        assert report["timestamp"] == ""


class TestCredentialSerial:
    """The serial a document states is the one a verifier reports."""

    def _cert(self, tmp_path: Path) -> Path:
        cert = tmp_path / "chain.pem"
        cert.write_text("-----BEGIN CERTIFICATE-----\n...\n", encoding="utf-8")
        return cert

    def test_the_serial_is_reported_in_decimal(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """c2patool answers cert_serial_number in decimal and openssl in hex."""
        cert = self._cert(tmp_path)
        monkeypatch.setattr(
            c2pa.subprocess,
            "run",
            lambda *a, **k: subprocess.CompletedProcess(
                a, 0, "serial=3A1BCAD592760923E9D3F676EE22AECB61E7125D\n", ""
            ),
        )

        assert c2pa.credential_serial({"C2PA_CERT": str(cert)}) == (
            "331741254184725552761002347532885476750882443869"
        )

    def test_no_certificate_configures_no_serial(self) -> None:
        assert c2pa.credential_serial({}) == ""
        assert c2pa.credential_serial({"C2PA_CERT": "/nonexistent"}) == ""

    def test_a_certificate_that_cannot_be_read_states_no_serial(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cert = self._cert(tmp_path)
        monkeypatch.setattr(
            c2pa.subprocess,
            "run",
            lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "bad"),
        )

        assert c2pa.credential_serial({"C2PA_CERT": str(cert)}) == ""

    def test_the_inline_credential_states_its_serial(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Both credential arrangements reach the mark, so neither hides its serial."""
        cert = self._cert(tmp_path)
        monkeypatch.setattr(
            c2pa.subprocess,
            "run",
            lambda *a, **k: subprocess.CompletedProcess(a, 0, "serial=0F\n", ""),
        )

        assert c2pa.credential_serial({"C2PA_SIGN_CERT": str(cert)}) == "15"


class TestSignerArgs:
    def test_only_the_signer_path_is_passed_to_the_tool(self) -> None:
        """c2patool has no flag for a time stamp authority."""
        config = c2pa.SigningConfig(
            signer_path="/usr/local/bin/signer",
            tsa_url="http://timestamp.digicert.com",
        )

        args = c2pa._signer_args(config)

        assert args == ["--signer-path", "/usr/local/bin/signer"]

    def test_no_credential_path_yields_no_arguments(self) -> None:
        assert c2pa._signer_args(c2pa.SigningConfig()) == []


class TestSourceRecord:
    """The claim states the source revision its signature covers."""

    def test_the_digest_is_the_source_document(self, tmp_path: Path) -> None:
        import hashlib

        from sdb.artifact import _source_record

        qmd = tmp_path / "doc.qmd"
        qmd.write_bytes(b"---\ntitle: T\n---\n")
        pdf = tmp_path / "doc.pdf"
        pdf.write_bytes(b"%PDF")

        record = _source_record(qmd, tmp_path, pdf)

        assert record["sha256"] == hashlib.sha256(qmd.read_bytes()).hexdigest()
        assert record["path"] == "doc.qmd"
        assert record["asset"] == "doc.pdf"

    def test_a_source_outside_the_root_is_still_named_and_digested(
        self, tmp_path: Path
    ) -> None:
        from sdb.artifact import _source_record

        qmd = tmp_path / "doc.qmd"
        qmd.write_bytes(b"x")
        elsewhere = tmp_path / "root"
        elsewhere.mkdir()

        record = _source_record(qmd, elsewhere, tmp_path / "doc.pdf")

        assert record["path"] == "doc.qmd"
        assert len(record["sha256"]) == 64


class TestHandler:
    def test_signing_writes_into_the_asset_rather_than_beside_it(self) -> None:
        handler = C2PAArtifactHandler()
        assert handler.writes_beside_primary is False

    def test_a_binding_is_not_a_file_a_later_run_collects(self) -> None:
        assert get_linked_artifact_extensions("pdf", {"c2pa": True}) == []

    def test_the_signing_handler_is_selected_by_the_same_flag(self) -> None:
        assert get_signing_handlers("pdf", {"c2pa": True})
        assert get_signing_handlers("pdf", {}) == []

    def test_the_binding_extension_names_no_sidecar(self) -> None:
        assert C2PA_BINDING_EXTENSION != "c2pa"

    def test_a_missing_manifest_fails_before_any_tool_is_resolved(
        self, tmp_path: Path
    ) -> None:
        handler = C2PAArtifactHandler()
        with pytest.raises(c2pa.C2PAError) as exc:
            handler.generate(
                tmp_path / "doc.qmd", "pdf", tmp_path / "doc.pdf", tmp_path, {"c2pa": True}
            )
        assert "c2pa_manifest.json" in str(exc.value)

    def test_no_credential_fails_rather_than_signing_with_the_test_certificate(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for name in (
            "C2PA_SIGNER_PATH",
            "C2PA_SIGN_CERT",
            "C2PA_PRIVATE_KEY",
        ):
            monkeypatch.delenv(name, raising=False)
        (tmp_path / "doc.c2pa_manifest.json").write_text(
            json.dumps({"assertions": [{"label": "a", "data": {}}]}), encoding="utf-8"
        )
        handler = C2PAArtifactHandler()
        with pytest.raises(c2pa.C2PAError) as exc:
            handler.generate(
                tmp_path / "doc.qmd", "pdf", tmp_path / "doc.pdf", tmp_path, {"c2pa": True}
            )
        assert "no signing credential" in str(exc.value)

    def test_an_html_target_is_refused(self, tmp_path: Path) -> None:
        """c2patool embeds a manifest into an asset, and a URL is not one."""
        (tmp_path / "doc.c2pa_manifest.json").write_text(
            json.dumps({"assertions": [{"label": "a", "data": {}}]}), encoding="utf-8"
        )
        handler = C2PAArtifactHandler()
        with pytest.raises(c2pa.C2PAError) as exc:
            handler.generate(
                tmp_path / "doc.qmd", "html", tmp_path / "doc.html", tmp_path, {"c2pa": True}
            )
        assert "PDF" in str(exc.value)


class TestSignAsset:
    def test_a_failed_signature_leaves_the_document_untouched(
        self, tmp_path: Path
    ) -> None:
        asset = tmp_path / "doc.pdf"
        asset.write_bytes(b"%PDF-1.7 unsigned")
        script = tmp_path / "c2patool"
        script.write_text("#!/bin/sh\necho 'type is unsupported' >&2\nexit 1\n", encoding="utf-8")
        script.chmod(0o755)

        with pytest.raises(c2pa.C2PAError):
            c2pa.sign_asset(
                asset_path=asset,
                assertions=[{"label": "a", "data": {}}],
                title="doc",
                tool=str(script),
                config=c2pa.SigningConfig(signer_path="/bin/false"),
                claim_generator="sdb",
            )
        assert asset.read_bytes() == b"%PDF-1.7 unsigned"

    def test_a_signed_copy_replaces_the_asset(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        asset = tmp_path / "doc.pdf"
        asset.write_bytes(b"unsigned")
        script = tmp_path / "c2patool"
        # Signing mode is the run that names an output; validation reads the file.
        script.write_text(
            "#!/bin/sh\n"
            "output=''\n"
            "while [ $# -gt 0 ]; do\n"
            "  if [ \"$1\" = '-o' ]; then output=\"$2\"; fi\n"
            "  shift\n"
            "done\n"
            "if [ -n \"$output\" ]; then printf 'signed' > \"$output\" && "
            "echo '{\"validation_state\":\"Valid\",\"validation_results\":{\"activeManifest\":"
            "{\"failure\":[{\"code\":\"signingCredential.untrusted\"}]}},"
            "\"manifests\":{\"m\":{\"signature_info\":{\"issuer\":\"SSCCS.org\"}}}}'; "
            "exit 0; fi\n"
            "exit 1\n",
            encoding="utf-8",
        )
        script.chmod(0o755)

        # c2patool exits nonzero when its JSON is piped but nobody reads it, and
        # the stub writes a one-byte file. Both are stubbed here: the signing run
        # writes the output, and the validation run answers a manifest report.
        original = subprocess.run
        report = json.dumps(
            {
                "validation_state": "Valid",
                "validation_results": {
                    "activeManifest": {
                        "failure": [{"code": "signingCredential.untrusted"}]
                    }
                },
                "manifests": {"m": {"signature_info": {"issuer": "SSCCS.org"}}},
            }
        )

        def _run(cmd, **kwargs):
            if "-o" not in cmd:
                return subprocess.CompletedProcess(cmd, 0, report, "")
            return original(cmd, **kwargs)

        monkeypatch.setattr(subprocess, "run", _run)
        signature = c2pa.sign_asset(
            asset_path=asset,
            assertions=[{"label": "a", "data": {}}],
            title="doc",
            tool=str(script),
            config=c2pa.SigningConfig(signer_path="/bin/false"),
            claim_generator="sdb",
        )
        assert asset.read_bytes() == b"signed"
        assert signature.trusted is False
        assert signature.issuer == "SSCCS.org"
        assert signature.sha256 == c2pa.file_digest(asset)


class TestSigningDefinition:
    """What the tool reads to sign, and where the credential goes."""

    def test_a_signer_program_keeps_the_credential_out(self) -> None:
        config = c2pa.SigningConfig(
            signer_path="/usr/local/bin/signer",
            sign_cert="/c.pem",
            private_key="/k.pem",
        )

        definition = c2pa.signing_definition(config, "doc", [], "sdb")

        assert "sign_cert" not in definition
        assert "private_key" not in definition
        assert "alg" not in definition

    def test_an_inline_credential_reaches_the_definition(self) -> None:
        config = c2pa.SigningConfig(
            sign_cert="/c.pem", private_key="/k.pem", alg="es256"
        )

        definition = c2pa.signing_definition(config, "doc", [], "sdb")

        assert definition["sign_cert"] == "/c.pem"
        assert definition["private_key"] == "/k.pem"
        assert definition["alg"] == "es256"

    def test_the_source_record_survives_the_credential(self) -> None:
        config = c2pa.SigningConfig(sign_cert="/c.pem", private_key="/k.pem")

        definition = c2pa.signing_definition(
            config, "doc", [], "sdb", {"path": "doc.qmd"}
        )

        labels = [assertion["label"] for assertion in definition["assertions"]]
        assert labels == [c2pa.BUILD_SOURCE_LABEL]


class TestSigningReplacesTheAsset:
    """A failed copy must leave the document a reader opens untouched."""

    @staticmethod
    def _files(tmp_path: Path) -> tuple[Path, Path]:
        target = tmp_path / "doc.pdf"
        target.write_bytes(b"%PDF-original")
        source = tmp_path / "signed.pdf"
        source.write_bytes(b"%PDF-signed")
        return source, target

    def test_the_signed_copy_replaces_the_asset(self, tmp_path: Path) -> None:
        source, target = self._files(tmp_path)

        c2pa._replace_with(source, target)

        assert target.read_bytes() == b"%PDF-signed"
        assert not (tmp_path / ".doc.pdf.signed").exists()

    def test_a_failed_copy_leaves_the_asset_alone(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        source, target = self._files(tmp_path)

        def explode(*args, **kwargs):
            raise OSError("disk full")

        monkeypatch.setattr(c2pa.shutil, "copy2", explode)

        with pytest.raises(OSError):
            c2pa._replace_with(source, target)

        assert target.read_bytes() == b"%PDF-original"
        assert not (tmp_path / ".doc.pdf.signed").exists()


class TestTheUserIdentityFile:
    """A host that keeps its credential on disk signs without a profile."""

    def _config(self, tmp_path: Path, text: str) -> Path:
        config = tmp_path / "sdbs"
        config.mkdir()
        (config / "c2pa.env").write_text(text, encoding="utf-8")
        return config

    def test_the_file_fills_the_variables_a_build_reads(
        self, tmp_path: Path
    ) -> None:
        config = self._config(
            tmp_path,
            '# identity\nexport C2PA_KEY="key.pem"\nC2PA_CERT=c.pem\nUNRELATED=1\n',
        )
        env = {"XDG_CONFIG_HOME": str(tmp_path)}

        path = c2pa.load_user_identity(env)

        assert path == config / "c2pa.env"
        assert env["C2PA_KEY"] == "key.pem"
        assert env["C2PA_CERT"] == "c.pem"
        assert "UNRELATED" not in env

    def test_a_variable_already_set_wins(self, tmp_path: Path) -> None:
        self._config(tmp_path, "C2PA_KEY=from-file.pem\n")
        env = {"XDG_CONFIG_HOME": str(tmp_path), "C2PA_KEY": "from-shell.pem"}

        c2pa.load_user_identity(env)

        assert env["C2PA_KEY"] == "from-shell.pem"

    def test_a_host_without_the_file_adds_nothing(self, tmp_path: Path) -> None:
        env = {"XDG_CONFIG_HOME": str(tmp_path)}

        assert c2pa.load_user_identity(env) is None
        assert "C2PA_KEY" not in env
