# SDBS

A build layer for technical documentation sites, driven by Quarto.

SDBS owns what a documentation project would otherwise repeat by hand: target discovery, the pre-build repairs a Quarto render needs, an artifact cache keyed on source, publication as a website or as an article distribution, external deploy channels, and C2PA signing of the PDFs it publishes. It is a library and a CLI. It does not own a site's content, styling, or deployment provider.

## Quick Start

The image carries the toolchain Quarto needs, including LaTeX:

```bash
docker pull ghcr.io/ssccsorg/sdbs:latest
docker run --rm -v "$PWD":/work -w /work \
  ghcr.io/ssccsorg/sdbs:latest sdb init docs
docker run --rm -v "$PWD":/work -w /work \
  ghcr.io/ssccsorg/sdbs:latest sdb build docs --website
```

From a checkout, install the package and bring your own Quarto:

```bash
git clone https://github.com/ssccsorg/sdbs.git
cd sdbs
pip install -e .
```

The project is not published to PyPI, and `pip install sdb` installs an unrelated package.

A minimal project ships under `examples/quickstart`; `./examples/build.sh quickstart` builds it with the local install, or with Docker when Quarto is absent.

## CLI

| Command | Purpose |
|---|---|
| `sdb init <dir>` | Scaffold a docs directory. `--template default\|advanced` |
| `sdb build <root>` | Render every target. `--website`, `--article`, `-j N` |
| `sdb pre <root>` | Run the pre-build sequence only |
| `sdb render <name>…` | Render selected documents by short name |
| `sdb check <root>` | Validate links and citations |
| `sdb deploy <root>` | Run the deploy plugins `_deploy.yml` activates |
| `sdb plugins <dir>` | List the plugins it resolves |
| `sdb clean <root> [all]` | Remove build output; `all` removes the caches too |

`build` and `render` accept a short name as well as a target name: the best match wins and every other match is named. A short name is matched against `.qmd` documents, so a `.md` target is reached by its target name. A root that is not a directory stops the command and is named, so a wrong working directory fails where it happens.

## Outputs

`--website` renders the Quarto website profile and owns the site directory, which it clears before rendering. `--article` renders each target's PDF and assembles the distribution it is published as: the PDF, the LaTeX source a `keep-tex` format leaves, the figures, and the `_files` entry the document inputs. A target configured to sign is signed after its render and before the collection.

An article build goes through the renderer rather than the site orchestration, so `--sequence`, `--jobs`, `--parallel-formats`, and the `snapshot` target are refused rather than ignored. The pre-build sequence still runs, so an article's version stamp agrees with the one a full build writes.

## Cache

Rendered output is kept in `.sdbtmp_cache` under the document's target name, and Quarto's Jupyter cache in `.sdbtmp_jupyter`. Both live in the directory the command ran in, so a workflow caches them at its checkout root and nothing is written outside the tree.

Every directory the build writes for itself carries the `.sdbtmp_` marker, and the engine reads no directory that carries it, so a project needs no ignore rule of its own. The one exception is `_sdbtmp_build`, the scratch copy a parallel website build renders from, because a hidden component stops Quarto's project search.

The cache key is a function of the source. An unchanged document reuses its artifact; a changed source or configuration re-renders it.

## Deploy plugins

`sdb deploy` runs external programs listed in `_deploy.yml`. SDBS carries no plugin code and imports none.

```yaml
# <docs root>/plugins/mychannel/manifest.yml
manifest: 1
name: mychannel
command: [python3, __main__.py]
interface:
  artifact: directory
  options: [bucket, prefix]
```

```yaml
# <docs root>/_deploy.yml
deploy:
  - plugin: mychannel
    documents: [pdf]
    options: {bucket: example-private, prefix: project/docs}
```

An activation names what it publishes in exactly one way. `artifact` is a directory to upload. `documents` is a list of extensions selected out of the build output, skipping paths inside a page's asset directory, and `source` names that output when it is not `_site`. The engine copies the selection into a directory it owns, hands it to the plugin, and removes it afterwards. A PDF the build recorded as signed is checked for its manifest before the plugin runs.

The plugin path is `--plugin-path`, then `SDB_PLUGIN_PATH`, then `<docs root>/plugins`, first match wins, so a deployment can replace a plugin a project ships. A missing plugin is skipped unless the activation sets `require: true` or the run passes `--require-all`. An option the manifest does not declare fails the run, which is what makes a typo visible.

Across the boundary: one JSON request on stdin, one JSON result on stdout, non-zero exit on failure.

```json
{"deploy": 1, "plugin": "mychannel", "artifact": "/abs/path", "options": {}, "dry_run": false}
{"deploy": 1, "ok": true, "uploaded": 164, "deleted": 0, "urls": [], "message": ""}
```

Credentials travel in the environment, never in the request. Deploy is its own invocation, so the render, which executes project code, never holds upload credentials.

`plugins/s3` is a reference plugin, its manifest at [`plugins/s3/manifest.yml`](plugins/s3/manifest.yml): an S3-compatible upload taking `bucket`, `prefix`, `endpoint`, `region`, `delete`, and an `auth.mode` of `none`, `access`, or `presigned`. It signs its own requests with the standard library, pinned against the published SigV4 vectors.

## Pre-build sequence

`pre` and every `build` run the same sequence before rendering.

- Latest docs: regenerate `_include/_updated_docs_list.qmd` from git-tracked documents.
- Path resolution: resolve relative asset paths and includes.
- Footnote deduplication: keep the first use of each footnote tag.
- Label text: convert Unicode math letters in headings and figure or table captions to inline math, so a LaTeX label title stays stable across runs.
- Formatting: `rumdl fmt`.
- Metadata: write the `_metadata.tex` a PDF or beamer header consumes, and repair a header that names a metadata macro without referencing the file that declares it.

The metadata step names each inconsistency it can see, and each is switched on its own under `metadata:` in `build.yml`:

```yaml
metadata:
  disabled: [affiliation-blank]   # a case name; a typo is reported
  report_only: false              # report every finding, write nothing
```

### Metadata Cases

The cases, in the order they run:

- `document-outside-root`: a document that resolves out of the docs root is skipped, which is what a symlinked document looks like.
- `input-missing`: a header input that does not exist and whose name does not follow the `*_metadata.tex` convention is reported, since nothing here creates it.
- `reference-missing`: a header that names a generated macro with no reference gets the reference inserted behind `\IfFileExists`, and a header with no editable line is reported.
- `reference-unguarded`: an input that is not behind `\IfFileExists` is put there, with the macros the header uses declared empty, so a render that never reaches sdbs compiles; a reference in a form the step cannot rewrite is reported.
- `invalid-front-matter`: front matter that does not parse stops generation for that document rather than writing a file of empty macros.
- `declared-metadata-missing`: a `metadata-files` entry the tree does not carry is reported and skipped.
- `affiliation-url-from-author-key`: an affiliation with no url takes the url the same author entry declares at author level.
- `affiliation-url-from-domain`: an affiliation with no url takes its domain with the `https://` scheme.
- `affiliation-domain-from-url`: an affiliation with no domain takes the host of its url.
- `affiliation-blank`: an affiliation whose url or domain a header links with, and that nothing can supply, is reported; the declaration is left alone.
- `reference-outside-root`: a reference that resolves out of the docs root is reported per target and left alone.
- `shared-target`: several documents referencing one generated file is reported once, with the document that supplies the stamp.
- `metadata-file-missing-or-stale`: the generated file is written when it is missing or older than the document and its `metadata-files`.

A repair that a disabled case depends on is held back with it. A new case has to reach every list that names the cases, and a test compares those lists so one cannot be left behind. The sequence is idempotent, and it tolerates a step that fails because an absent optional tool must not fail a build: it reports how many steps completed and names the rest.

`sdb render` skips the sequence but still runs the metadata step for the documents it selects, because a header reads that file and a new document would otherwise fail on a missing input.

## Signed documents

A target that sets `c2pa: true` is signed after its render, and a build that cannot produce a valid signature fails rather than publish an unsigned document. The signature is a C2PA manifest store inside the PDF, so it travels with the file and survives a copy. Nothing is written beside it.

What the signature asserts comes from `<stem>.c2pa_manifest.json` beside the document. It declares assertions only: credentials, algorithm, and time stamp authority belong to the build environment, and the loader refuses a manifest that carries them.

The pre-build sequence writes `_files/<stem>_provenance.json` holding `signed`, `serial`, `source_sha256`, and `document`. Both surfaces read that record: a `Signed` entry in an HTML page's title grid, and a `-C2PA` suffix on a PDF's version mark, each carrying the leading digits of the certificate serial that a validator reports as `cert_serial_number`. A build holding no credential records nothing and marks nothing, and a target that stops asking for a signature loses its record.

Credentials: `C2PA_SIGNER_PATH` names a program that signs claim bytes, which keeps the private key outside the build, with `C2PA_KEY` and `C2PA_CERT` naming the key and chain it reads. `C2PA_SIGN_CERT` and `C2PA_PRIVATE_KEY` pass a pair directly and exist for development. `C2PATOOL` overrides the binary, `C2PA_TSA_URL` adds an RFC 3161 time stamp without which a signature expires with its certificate, and `C2PA_REQUIRE_TRUST` refuses a credential that is not on a trust list.

A command started without these exported reads `~/.config/sdbs/c2pa.env`, one `NAME=value` per line with `export` and quotes allowed. An exported variable wins, and a host without the file signs nothing.

`c2patool` 0.29.0 or newer is required, because 0.29.0 is the first release that writes a PDF manifest.

`scripts/c2pa-make-identity <dir>` writes an issuing CA and a signing certificate, and prints the variables to export. Keep the directory outside any repository. The result validates and reports `signingCredential.untrusted`, which is the limit until a certificate chaining to the C2PA trust list is obtained.

## Development

```bash
pip install -e .
python -m pytest tests/ -v
docker build -t ghcr.io/ssccsorg/sdbs:latest .
```

Tests live under `tests/`, and `tests/workflow/` holds the end-to-end suites that run inside the image.

## Documentation

- [SDBS](https://docs.ssccs.org/projects/sdbs/index.html): the build architecture, the parallel build model, and the LLMs pipeline.
- [Single-Path Artifact Pipeline](https://docs.ssccs.org/projects/sdbs/ci_observations.html): one image carrying emulation, RTL verification, and documentation.
- [The Living Corpus](https://docs.ssccs.org/projects/sdbs/knowledge_base_vision.html): the knowledge-ization engine.
- [Signed Documents](https://docs.ssccs.org/projects/sdbs/signed_documents.html): what a signature on a published PDF states.

## License

Apache 2.0
