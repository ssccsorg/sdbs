#!/usr/bin/env bash
# ===========================================================================
# tests/workflow/ssccs/run.sh -- Full production workflow test
#
# Executes ``sdb build docs --website`` against a real ssccs checkout in
# two phases and reports results for both.
#
# Phase 1 (cold):  no cache -- every target renders from scratch
# Phase 2 (warm):  cache pre-populated by phase 1 -- every target hits cache
#
# Usage:
#   ./tests/workflow/ssccs/run.sh                       # clone fresh
#   SSCCS_REPO=/path ./tests/workflow/ssccs/run.sh      # reuse local checkout
#
# Exit status:
#   0  -- both phases pass, all output files verified
#   1  -- any phase failed or output missing
# ===========================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
SDBS_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"

# ------------------------------------------------------------------
# Prerequisites
# ------------------------------------------------------------------
command -v quarto >/dev/null 2>&1 || { echo "[FAIL] quarto not found on PATH"; exit 1; }
command -v rumdl  >/dev/null 2>&1 || { echo "[FAIL] rumdl not found on PATH";  exit 1; }

# ------------------------------------------------------------------
# A signing identity
#
# The ssccs configuration signs four targets, so a build without a credential
# fails. A throwaway identity keeps the test independent of the deployment's,
# and the key stays in a directory the run removes.
# ------------------------------------------------------------------
C2PA_TOOL="${C2PATOOL:-$(command -v c2patool || true)}"
if [ -z "$C2PA_TOOL" ] || [ ! -x "$SDBS_ROOT/scripts/c2pa-make-identity" ]; then
  echo "[FAIL] c2patool or scripts/c2pa-make-identity is missing, and the"
  echo "       ssccs configuration signs four targets, so the build cannot run."
  exit 1
fi
IDENTITY_DIR=$(mktemp -d /tmp/c2pa_identity.XXXXXX)
trap 'rm -rf "$IDENTITY_DIR"' EXIT
eval "$("$SDBS_ROOT/scripts/c2pa-make-identity" "$IDENTITY_DIR" 2>/dev/null)"
export C2PA_KEY C2PA_CERT C2PA_SIGNER_PATH
if [ ! -f "${C2PA_KEY:-}" ] || [ ! -f "${C2PA_CERT:-}" ]; then
  echo "[FAIL] the signing identity was not created in $IDENTITY_DIR"
  exit 1
fi
echo "[INFO] Throwaway signing identity: $IDENTITY_DIR"

# ------------------------------------------------------------------
# Source checkout
# ------------------------------------------------------------------
SSCCS_REPO="${SSCCS_REPO:-}"

if [ -z "$SSCCS_REPO" ]; then
  CLONE_DIR=$(mktemp -d /tmp/ssccs_workflow.XXXXXX)
  echo "[INFO] Cloning ssccsorg/ssccs into $CLONE_DIR ..."
  git clone --depth 1 --single-branch "https://github.com/ssccsorg/ssccs" "$CLONE_DIR"
  SSCCS_REPO="$CLONE_DIR"
  CLEANUP_CLONE=1
else
  echo "[INFO] Using existing checkout: $SSCCS_REPO"
  CLEANUP_CLONE=0
fi

if [ ! -d "$SSCCS_REPO/docs" ]; then
  echo "[FAIL] docs/ not found in $SSCCS_REPO"
  exit 1
fi

# ------------------------------------------------------------------
# Clean docs copy (strip cached artifacts)
# ------------------------------------------------------------------
BUILD_DIR=$(mktemp -d /tmp/ssccs_build.XXXXXX)
echo "[INFO] Clean docs copy: $BUILD_DIR/docs"

rsync -a --delete \
  --exclude='.sdbtmp_*' \
  --exclude='_sdbtmp_build' \
  --exclude=_site \
  --exclude=_llms \
  --exclude='*_files' \
  --exclude='*_libs' \
  --exclude='*_output' \
  --exclude='*_pages' \
  --exclude='*.html' \
  "$SSCCS_REPO/docs/" "$BUILD_DIR/docs/"

# The docs page for the proof of concept includes a table its generator builds
# from the PoC sources at the repository root, so the tree a real checkout has
# comes along. A docs-only copy leaves the generator without its input, and the
# page then fails on the include.
if [ -d "$SSCCS_REPO/poc" ]; then
  rsync -a "$SSCCS_REPO/poc/" "$BUILD_DIR/poc/"
fi

# ------------------------------------------------------------------
# Converge the copy before measuring the cache
#
# The project's own pre-build writes a hash of the document set, and it runs
# before the steps that heal those documents. A first pass therefore records
# the hash of the tree it is about to change, and a second pass is what makes
# the tree and its hash agree. Measuring a cache on an unconverged copy reads
# that convergence as a cache miss.
# ------------------------------------------------------------------
PRE_LOG=$(mktemp /tmp/ssccs_pre.XXXXXX)
for pass in 1 2; do
  echo "[INFO] Converging the copy (pass $pass)"
  PYTHONPATH="$SDBS_ROOT/src${PYTHONPATH:+:$PYTHONPATH}" \
    python3 -m sdb.cli pre "$BUILD_DIR/docs" > "$PRE_LOG" 2>&1 || {
      echo "[FAIL] sdb pre failed on the copy"
      tail -20 "$PRE_LOG"
      exit 1
    }
done
rm -f "$PRE_LOG"

# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

check_file() {
  local path="$1"
  local label="$2"
  if [ -f "$path" ]; then
    echo "    [OK]   $label  ->  $path"
  else
    echo "    [FAIL] $label  ->  $path  (missing)"
    return 1
  fi
}

check_signed() {
  local pdf="$1"
  local label="$2"
  if [ ! -f "$pdf" ]; then
    echo "    [FAIL] $label  ->  $pdf  (missing)"
    return 1
  fi
  local info
  info=$("$C2PA_TOOL" "$pdf" --info 2>&1)
  case "$info" in
    *"No C2PA Manifests"*)
      echo "    [FAIL] $label  ->  $pdf carries no manifest"
      return 1
      ;;
  esac
  if ! "$C2PA_TOOL" "$pdf" --detailed 2>/dev/null | grep -q "org.ssccs.build.source"; then
    echo "    [FAIL] $label  ->  $pdf does not state the source it was built from"
    return 1
  fi
  echo "    [OK]   $label  ->  manifest, with the source assertion"
  return 0
}

check_html() {
  local path="$1"
  local label="$2"
  if [ ! -f "$path" ]; then
    echo "    [FAIL] $label  ->  $path  (missing)"
    return 1
  fi
  if grep -q '<!DOCTYPE html>' "$path" || grep -q '<html' "$path"; then
    echo "    [OK]   $label  ->  $path  (valid HTML)"
  else
    echo "    [WARN] $label  ->  $path  (exists, but no HTML tag found)"
  fi
}

run_phase() {
  local label="$1"
  local docs_dir="$2"
  local log="$3"

  echo ""
  echo "========================================================"
  echo "  Phase $label"
  echo "  sdb build docs --website"
  echo "========================================================"
  echo ""

  local start end duration
  start=$(date +%s)

  cd "$SDBS_ROOT"
  PYTHONPATH="$SDBS_ROOT/src${PYTHONPATH:+:$PYTHONPATH}" \
    python3 -m sdb.cli build "$docs_dir" --website 2>&1 | tee "$log"
  local ok
  ok=${PIPESTATUS[0]}

  end=$(date +%s)
  duration=$(( end - start ))

  echo ""
  echo "  --- Phase $label finished (exit $ok, ${duration}s) ---"
  echo ""

  # Store duration for summary
  echo "$duration" > "$log.dur"

  return "$ok"
}

check_cache() {
  local log="$1"
  local label="$2"
  local expect="$3"
  local line
  line=$(grep -o "Cache: [0-9]* artifact(s) written, [0-9]* target(s) served entirely from the cache" "$log" | tail -1)
  if [ -z "$line" ]; then
    echo "    [FAIL] $label  ->  the build reported no cache line"
    return 1
  fi
  echo "      $line"
  case "$expect" in
    warm)
      case "$line" in
        "Cache: 0 artifact(s) written, "*) echo "    [OK]   $label  ->  the cache served every target" ;;
        *) echo "    [FAIL] $label  ->  a warm build rendered again: $line"; return 1 ;;
      esac
      ;;
    cold)
      case "$line" in
        "Cache: 0 artifact(s) written, "*) echo "    [FAIL] $label  ->  a cold build cached nothing"; return 1 ;;
        *) echo "    [OK]   $label  ->  the cold build cached what it rendered" ;;
      esac
      ;;
  esac
}

verify_outputs() {
  local docs_dir="$1"
  local label="$2"
  local failed=0

  local site
  site="$docs_dir/_site"

  echo ""
  echo "  --- $label output verification ---"
  echo ""
  check_html   "$site/index.html"     "index.qmd -> HTML"     || failed=1
  check_html   "$site/code_of_conduct.html" "code_of_conduct.qmd -> HTML" || failed=1
  check_signed "$site/projects/nexus/whitepaper.pdf" "$label signed PDF" || failed=1
  check_file   "$docs_dir/_include/_updated_docs_list.qmd" "pre-build: _updated_docs_list.qmd" || failed=1
  check_file   "$docs_dir/_llms/llms.txt"                  "post-render: llms.txt"           || failed=1

  if [ "$failed" -ne 0 ]; then
    echo ""
    echo "  [FAIL] $label output verification failed"
  else
    echo ""
    echo "    * All outputs verified *"
  fi
  echo ""

  return "$failed"
}

# ------------------------------------------------------------------
# Phase 1 -- cold build (no cache)
# ------------------------------------------------------------------
LOG1=$(mktemp /tmp/ssccs_phase1.XXXXXX)
run_phase "1 (cold)" "$BUILD_DIR/docs" "$LOG1" || { echo "[FAIL] Phase 1 build failed"; exit 1; }
verify_outputs "$BUILD_DIR/docs" "Phase 1" || { echo "[FAIL] Phase 1 output verification failed"; exit 1; }
check_cache "$LOG1" "Phase 1 cache" cold || { echo "[FAIL] Phase 1 cache check failed"; exit 1; }

# The digest is what the warm phase has to reproduce. A re-render would differ
# even when every output looks the same, so equality is the proof that the
# cache served the file rather than the renderer.
SIGNED_PDF="$BUILD_DIR/docs/_site/projects/nexus/whitepaper.pdf"
COLD_DIGEST=$(sha256sum "$SIGNED_PDF" | cut -d' ' -f1)

# ------------------------------------------------------------------
# Phase 2 -- warm build (reuse cache populated by phase 1)
#
# Same command, same docs copy -- cache from phase 1 should make this
# instant (all cache hits, no actual rendering).
# ------------------------------------------------------------------
LOG2=$(mktemp /tmp/ssccs_phase2.XXXXXX)
run_phase "2 (warm)" "$BUILD_DIR/docs" "$LOG2" || { echo "[FAIL] Phase 2 build failed"; exit 1; }
verify_outputs "$BUILD_DIR/docs" "Phase 2" || { echo "[FAIL] Phase 2 output verification failed"; exit 1; }
check_cache "$LOG2" "Phase 2 cache" warm || { echo "[FAIL] Phase 2 cache check failed"; exit 1; }

WARM_DIGEST=$(sha256sum "$SIGNED_PDF" | cut -d' ' -f1)
if [ "$COLD_DIGEST" = "$WARM_DIGEST" ]; then
  echo "    [OK]   the warm phase restored the signed PDF byte for byte"
else
  echo "    [FAIL] the warm phase produced a different PDF than the cold phase"
  echo "           cold $COLD_DIGEST"
  echo "           warm $WARM_DIGEST"
  exit 1
fi

# ------------------------------------------------------------------
# Phase 3 -- an edited claim is not a cache hit
#
# The claim the signature is built from is a render input, so editing it has to
# reach the cache key. Otherwise the build serves the artifact signed under the
# assertions it no longer declares, and every deployed copy keeps stating them.
# ------------------------------------------------------------------
MANIFEST="$BUILD_DIR/docs/projects/nexus/whitepaper.c2pa_manifest.json"
cp "$MANIFEST" "$MANIFEST.phase2"
"${PYTHON:-python3}" - "$MANIFEST" <<'PY'
import json
import sys

path = sys.argv[1]
with open(path, encoding="utf-8") as handle:
    claim = json.load(handle)
claim.setdefault("assertions", []).append(
    {"label": "org.ssccs.cache-probe", "data": {"phase": "3"}}
)
with open(path, "w", encoding="utf-8") as handle:
    json.dump(claim, handle, indent=2)
PY

LOG3=$(mktemp /tmp/ssccs_phase3.XXXXXX)
run_phase "3 (claim edited)" "$BUILD_DIR/docs" "$LOG3" || { echo "[FAIL] Phase 3 build failed"; exit 1; }
check_cache "$LOG3" "Phase 3 cache" cold || { echo "[FAIL] an edited claim was served from the cache"; exit 1; }
if "$C2PA_TOOL" "$SIGNED_PDF" --detailed 2>/dev/null | grep -q "org.ssccs.cache-probe"; then
  echo "    [OK]   the rebuilt PDF states the edited claim"
else
  echo "    [FAIL] the rebuilt PDF does not state the edited claim"
  exit 1
fi
mv "$MANIFEST.phase2" "$MANIFEST"

# ------------------------------------------------------------------
# Summary
# ------------------------------------------------------------------
echo ""
echo "========================================================"
echo "  Summary"
echo "========================================================"
echo ""

echo "  Phase 1 (cold):  $(cat "$LOG1.dur")s"
echo "  Phase 2 (warm):  $(cat "$LOG2.dur")s"
echo "  Phase 3 (claim):  $(cat "$LOG3.dur")s"
echo ""

# ------------------------------------------------------------------
# Cleanup temporary logs and cloned repo
# ------------------------------------------------------------------
rm -f "$LOG1" "$LOG2" "$LOG3" "$LOG1.dur" "$LOG2.dur" "$LOG3.dur"
if [ "${CLEANUP_CLONE:-0}" -eq 1 ]; then
  rm -rf "$CLONE_DIR"
fi

echo "[INFO] Build output preserved at: $BUILD_DIR/docs"
echo "[INFO] Remove manually: rm -rf $BUILD_DIR"
echo ""

exit 0
