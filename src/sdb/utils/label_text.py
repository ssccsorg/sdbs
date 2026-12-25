r"""Heal Unicode math letters in LaTeX label text.

Quarto writes a section heading or a figure or table caption into the LaTeX
``.aux`` file as the title of a ``newlabel`` entry.  With hyperref and
unicode-math loaded, every letter unicode-math registers (Greek, letterlike
symbols, and the mathematical alphanumeric block, across scripts) has its
catcode changed to other.  Such a letter in a label title then compares as a
different token when the auxiliary file is read back, so LaTeX keeps
requesting another run until Quarto reaches its maximum run count.  Rewriting
the letter as an inline math command in the source keeps the title stable in
both HTML and PDF.  Letters of any script that unicode-math does not register
keep stable catcodes and stay as written.

The step edits only text that reaches a label title: ATX headings, the
``fig-cap``, ``fig-subcap``, ``tbl-cap`` and ``tbl-subcap`` code-cell options,
markdown image captions, and Pandoc table captions with a ``#tbl-`` label.
Body prose, fenced code bodies, inline code spans, link destinations and YAML
front matter are left alone.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from sdb.utils.latest import matches_exclude

logger = logging.getLogger(__name__)

# Commands for Unicode math letters. Greek letters keep their math commands;
# letterlike symbols and other registered letters use their standard LaTeX
# equivalent. Letters outside the unicode-math table, in any script, round-trip
# through the aux file with stable catcodes and stay as written.
_BASE_COMMANDS: Dict[str, str] = {
    "Α": r"\mathrm{A}",
    "Β": r"\mathrm{B}",
    "Γ": r"\Gamma",
    "Δ": r"\Delta",
    "Ε": r"\mathrm{E}",
    "Ζ": r"\mathrm{Z}",
    "Η": r"\mathrm{H}",
    "Θ": r"\Theta",
    "Ι": r"\mathrm{I}",
    "Κ": r"\mathrm{K}",
    "Λ": r"\Lambda",
    "Μ": r"\mathrm{M}",
    "Ν": r"\mathrm{N}",
    "Ξ": r"\Xi",
    "Ο": r"\mathrm{O}",
    "Π": r"\Pi",
    "Ρ": r"\mathrm{P}",
    "Σ": r"\Sigma",
    "Τ": r"\mathrm{T}",
    "Υ": r"\Upsilon",
    "Φ": r"\Phi",
    "Χ": r"\mathrm{X}",
    "Ψ": r"\Psi",
    "Ω": r"\Omega",
    "α": r"\alpha",
    "β": r"\beta",
    "γ": r"\gamma",
    "δ": r"\delta",
    "ε": r"\varepsilon",
    "ζ": r"\zeta",
    "η": r"\eta",
    "θ": r"\theta",
    "ι": r"\iota",
    "κ": r"\kappa",
    "λ": r"\lambda",
    "μ": r"\mu",
    "ν": r"\nu",
    "ξ": r"\xi",
    "ο": r"o",
    "π": r"\pi",
    "ρ": r"\rho",
    "ς": r"\varsigma",
    "σ": r"\sigma",
    "τ": r"\tau",
    "υ": r"\upsilon",
    "φ": r"\varphi",
    "χ": r"\chi",
    "ψ": r"\psi",
    "ω": r"\omega",
    # Variant and accented Greek forms.
    "ϐ": r"\beta",
    "ϑ": r"\vartheta",
    "ϒ": r"\Upsilon",
    "ϕ": r"\phi",
    "ϖ": r"\varpi",
    "ϰ": r"\varkappa",
    "ϱ": r"\varrho",
    "ϵ": r"\epsilon",
    "ϴ": r"\Theta",
    "ϲ": r"\varsigma",
    "Ϝ": r"\mathrm{F}",
    "ϝ": r"\mathrm{f}",
    "Ά": r"\acute{\mathrm{A}}",
    "Έ": r"\acute{\mathrm{E}}",
    "Ή": r"\acute{\mathrm{H}}",
    "Ί": r"\acute{\mathrm{I}}",
    "Ό": r"\acute{\mathrm{O}}",
    "Ύ": r"\acute{\Upsilon}",
    "Ώ": r"\acute{\Omega}",
    "ά": r"\acute{\alpha}",
    "έ": r"\acute{\varepsilon}",
    "ή": r"\acute{\eta}",
    "ί": r"\acute{\iota}",
    "ό": r"\acute{o}",
    "ύ": r"\acute{\upsilon}",
    "ώ": r"\acute{\omega}",
    "ϊ": r"\ddot{\iota}",
    "ϋ": r"\ddot{\upsilon}",
    "Ϊ": r"\ddot{\mathrm{I}}",
    "Ϋ": r"\ddot{\Upsilon}",
    "ΐ": r"\acute{\ddot{\iota}}",
    "ΰ": r"\acute{\ddot{\upsilon}}",
    # Letterlike symbols and other math letters.
    "ð": r"\eth",
    "Ƶ": r"\bar{Z}",
    "ℂ": r"\mathbb{C}",
    "ℇ": r"\mathrm{e}",
    "ℊ": r"\mathcal{g}",
    "ℋ": r"\mathcal{H}",
    "ℌ": r"\mathfrak{H}",
    "ℍ": r"\mathbb{H}",
    "ℎ": r"\mathrm{h}",
    "ℏ": r"\hbar",
    "ℐ": r"\mathcal{I}",
    "ℑ": r"\Im",
    "ℒ": r"\mathcal{L}",
    "ℓ": r"\ell",
    "ℕ": r"\mathbb{N}",
    "ℙ": r"\mathbb{P}",
    "ℚ": r"\mathbb{Q}",
    "ℛ": r"\mathcal{R}",
    "ℜ": r"\Re",
    "ℝ": r"\mathbb{R}",
    "ℤ": r"\mathbb{Z}",
    "ℨ": r"\mathfrak{Z}",
    "Å": r"\mathring{\mathrm{A}}",
    "ℬ": r"\mathcal{B}",
    "ℭ": r"\mathfrak{C}",
    "ℯ": r"\mathcal{e}",
    "ℰ": r"\mathcal{E}",
    "ℱ": r"\mathcal{F}",
    "Ⅎ": r"\mathrm{F}",
    "ℳ": r"\mathcal{M}",
    "ℴ": r"\mathcal{o}",
    "ℵ": r"\aleph",
    "ℶ": r"\beth",
    "ℷ": r"\gimel",
    "ℸ": r"\daleth",
    "ℼ": r"\mathbb{\pi}",
    "ℽ": r"\mathbb{\gamma}",
    "ℾ": r"\mathbb{\Gamma}",
    "ℿ": r"\mathbb{\Pi}",
    "ⅅ": r"\mathbb{D}",
    "ⅆ": r"\mathbb{d}",
    "ⅇ": r"\mathbb{e}",
    "ⅈ": r"\mathbb{i}",
    "ⅉ": r"\mathbb{j}",
}

_MATH_STYLE_TEMPLATES: Tuple[Tuple[str, str], ...] = (
    ("SANS-SERIF BOLD ITALIC ", r"\boldsymbol{\mathsf{%s}}"),
    ("SANS-SERIF BOLD ", r"\mathsf{\mathbf{%s}}"),
    ("SANS-SERIF ITALIC ", r"\mathsf{\mathit{%s}}"),
    ("SANS-SERIF ", r"\mathsf{%s}"),
    ("BOLD ITALIC ", r"\boldsymbol{%s}"),
    ("BOLD SCRIPT ", r"\boldsymbol{\mathcal{%s}}"),
    ("BOLD FRAKTUR ", r"\boldsymbol{\mathfrak{%s}}"),
    ("BOLD ", r"\mathbf{%s}"),
    ("ITALIC ", r"\mathit{%s}"),
    ("SCRIPT ", r"\mathcal{%s}"),
    ("FRAKTUR ", r"\mathfrak{%s}"),
    ("DOUBLE-STRUCK ", r"\mathbb{%s}"),
    ("MONOSPACE ", r"\mathtt{%s}"),
)

# Dotless bases were dropped from the basic table, so their mathematical forms
# have no plain base mapping.  Keep them out of _BASE_COMMANDS so the plain
# Turkish and other language letters written in a caption stay untouched.
_DOTLESS_COMMANDS: Dict[str, str] = {
    "ı": r"\imath",
    "ȷ": r"\jmath",
}


def _math_command(ch: str) -> Optional[str]:
    """Return an ASCII LaTeX command for a Unicode math letter, or None."""
    if ch.isascii():
        return None
    command = _BASE_COMMANDS.get(ch)
    if command is not None:
        return command
    name = unicodedata.name(ch, "")
    if not name.startswith("MATHEMATICAL "):
        return None
    rest = name[len("MATHEMATICAL "):]
    template = None
    for prefix, candidate in _MATH_STYLE_TEMPLATES:
        if rest.startswith(prefix):
            template = candidate
            break
    if template is None:
        return None
    base = unicodedata.normalize("NFKC", ch)
    if len(base) != 1:
        return None
    if base in _BASE_COMMANDS:
        return _BASE_COMMANDS[base]
    if base in _DOTLESS_COMMANDS:
        return _DOTLESS_COMMANDS[base]
    if base.isascii() and base.isalpha():
        return template % base
    return None


_CAPTION_KEYS = {"fig-cap", "fig-subcap", "tbl-cap", "tbl-subcap"}

_FENCE_RE = re.compile(r"^\s*(?P<fence>`{3,}|~{3,})(?P<info>.*)$")
_HEADING_RE = re.compile(r"^(?P<prefix>[ \t]{0,3}#{1,6}[ \t]+)(?P<content>.*)$")
_IMAGE_RE = re.compile(
    r"^(?P<prefix>[ \t]*!\[)(?P<alt>[^\]]*)(?P<rest>\]\([^)]*\).*)$"
)
_TABLE_CAPTION_RE = re.compile(
    r"^(?P<prefix>[ \t]*:[ \t]+)(?P<caption>.*?)(?P<attr>\{[ \t]*#tbl-[^}]*\}.*)$"
)
_OPTION_RE = re.compile(
    r"^(?P<lead>[ \t]*#\|[ \t]?)(?P<key>[A-Za-z0-9_-]+)"
    r"(?P<sep>[ \t]*:[ \t]*)(?P<value>.*)$"
)
_LIST_ITEM_RE = re.compile(
    r"^(?P<prefix>[ \t]*#\|[ \t]*-[ \t]*)(?P<value>.*)$"
)
_ANY_OPTION_LINE_RE = re.compile(r"^(?P<prefix>[ \t]*#\|)(?P<rest>.*)$")

_TEXT = 0
_CODE = 1
_MATH = 2
_URL = 3


def _code_span_ranges(line: str) -> List[Tuple[int, int]]:
    """Return ranges of text inside inline code spans on one line."""
    runs: List[Tuple[int, int]] = []
    i = 0
    n = len(line)
    while i < n:
        if line[i] == "`":
            j = i
            while j < n and line[j] == "`":
                j += 1
            runs.append((i, j))
            i = j
        else:
            i += 1

    ranges: List[Tuple[int, int]] = []
    k = 0
    while k + 1 < len(runs):
        ranges.append((runs[k][1], runs[k + 1][0]))
        k += 2
    if len(runs) % 2 == 1:
        ranges.append((runs[-1][1], len(line)))
    return ranges


def _find_dollar(fragment: str, start: int, double: bool) -> int:
    """Return the next unescaped dollar delimiter at or after ``start``."""
    i = start
    while i < len(fragment):
        if fragment[i] == "$" and (i == 0 or fragment[i - 1] != "\\"):
            if double:
                if fragment.startswith("$$", i):
                    return i
            else:
                return i
        i += 1
    return -1


def _context_kinds(fragment: str) -> List[int]:
    """Classify each character as text, code, math, or a link destination."""
    n = len(fragment)
    kinds = [_TEXT] * n

    def mark(start: int, end: int, kind: int) -> None:
        for i in range(max(0, start), min(n, end)):
            if kinds[i] == _TEXT:
                kinds[i] = kind

    for match in re.finditer(r"\]\([^)]*\)", fragment):
        mark(match.start(), match.end(), _URL)
    for start, end in _code_span_ranges(fragment):
        mark(start, end, _CODE)

    i = 0
    while i < n:
        if kinds[i] != _TEXT:
            i += 1
            continue
        if fragment[i] == "\\" and i + 1 < n and fragment[i + 1] in "()[]":
            close = "\\)" if fragment[i + 1] == "(" else "\\]"
            end = fragment.find(close, i + 2)
            if end != -1:
                mark(i, end + len(close), _MATH)
                i = end + len(close)
                continue
            i += 2
            continue
        if fragment[i] == "$":
            if fragment.startswith("$$", i):
                end = _find_dollar(fragment, i + 2, double=True)
                if end != -1:
                    mark(i, end + 2, _MATH)
                    i = end + 2
                    continue
            else:
                end = _find_dollar(fragment, i + 1, double=False)
                if end != -1:
                    mark(i, end + 1, _MATH)
                    i = end + 1
                    continue
        i += 1
    return kinds


def _scan_yaml_quotes(
    fragment: str, state: Optional[str], *, new_scalar: bool
) -> Tuple[List[bool], Optional[str]]:
    """Return double-quote flags for a YAML caption fragment.

    ``state`` is ``"`` or ``'`` when a quoted scalar began on an earlier line.
    Flags mark characters inside a double-quoted scalar, where inserted
    backslashes need to be doubled for YAML.
    """
    flags = [False] * len(fragment)
    i = 0
    mode = None if new_scalar else state
    flow = False
    if new_scalar:
        while i < len(fragment) and fragment[i] in " \t":
            i += 1
        if i < len(fragment) and fragment[i] in ('[', '{'):
            flow = True
        elif i >= len(fragment) or fragment[i] not in ('"', "'"):
            return flags, None
        else:
            mode = fragment[i]
            i += 1

    while i < len(fragment):
        ch = fragment[i]
        if mode is None and flow:
            if ch == '"':
                mode = '"'
            elif ch == "'":
                mode = "'"
            i += 1
            continue
        if mode == '"':
            if ch == "\\" and i + 1 < len(fragment):
                flags[i] = flags[i + 1] = True
                i += 2
                continue
            if ch == '"':
                mode = None
                i += 1
                continue
            flags[i] = True
            i += 1
            continue
        if mode == "'":
            if ch == "'":
                if i + 1 < len(fragment) and fragment[i + 1] == "'":
                    i += 2
                    continue
                mode = None
                i += 1
                continue
            i += 1
            continue
        i += 1
    return flags, mode


def _replacement(command: str, *, in_math: bool, double_quoted: bool) -> str:
    slash = "\\\\" if double_quoted else "\\"
    escaped = command.replace("\\", slash)
    return escaped if in_math else f"${escaped}$"


def _transform_fragment(
    body: str,
    start: int,
    double_quoted: List[bool],
    line_no: int,
    end: Optional[int] = None,
) -> Tuple[str, int]:
    """Convert Unicode math letters in a bounded fragment to inline math."""
    fragment = body[start:end]
    kinds = _context_kinds(fragment)
    parts: List[str] = []
    pos = 0
    changed = 0
    for index, ch in enumerate(fragment):
        command = _math_command(ch)
        if command is None:
            continue
        if kinds[index] in (_CODE, _URL):
            logger.warning(
                "Label text: math letter %r on line %d is inside code or a "
                "link destination and was left unchanged.",
                ch,
                line_no,
            )
            continue
        replacement = _replacement(
            command,
            in_math=kinds[index] == _MATH,
            double_quoted=(
                double_quoted[index] if index < len(double_quoted) else False
            ),
        )
        parts.append(fragment[pos:index])
        parts.append(replacement)
        pos = index + 1
        changed += 1
    if not changed:
        return body, 0
    suffix = body[end:] if end is not None else ""
    return body[:start] + "".join(parts) + fragment[pos:] + suffix, changed


def _split_eol(line: str) -> Tuple[str, str]:
    if line.endswith("\r\n"):
        return line[:-2], "\r\n"
    if line.endswith("\n"):
        return line[:-1], "\n"
    if line.endswith("\r"):
        return line[:-1], "\r"
    return line, ""


def _is_fence_close(body: str, char: str, length: int) -> bool:
    stripped = body.strip()
    return (
        len(stripped) >= length
        and set(stripped) == {char}
    )


def heal_label_text(text: str) -> Tuple[str, int]:
    """Convert Unicode math letters in label-bearing text to inline math.

    Returns the transformed document and the number of replacements.
    """
    lines = text.splitlines(keepends=True)
    if not lines:
        return text, 0

    in_front_matter = lines[0].lstrip("\ufeff").strip() == "---"
    in_fence = False
    fence_char = ""
    fence_length = 0
    executable = False
    option_block = False
    caption_state: Optional[str] = None
    total = 0
    out: List[str] = []

    for line_no, raw in enumerate(lines, 1):
        body, eol = _split_eol(raw)

        if in_front_matter:
            out.append(raw)
            if line_no > 1 and body.strip() == "---":
                in_front_matter = False
            continue

        fence_match = _FENCE_RE.match(body)
        if not in_fence and fence_match:
            fence_text = fence_match.group("fence")
            fence_char = fence_text[0]
            fence_length = len(fence_text)
            executable = bool(re.match(r"^\s*\{", fence_match.group("info")))
            option_block = executable
            caption_state = None
            in_fence = True
            out.append(raw)
            continue

        if in_fence:
            if fence_match and _is_fence_close(body, fence_char, fence_length):
                in_fence = False
                executable = False
                option_block = False
                caption_state = None
                out.append(raw)
                continue
            if not executable:
                out.append(raw)
                continue
            if not option_block:
                out.append(raw)
                continue
            if not _ANY_OPTION_LINE_RE.match(body):
                option_block = False
                caption_state = None
                out.append(raw)
                continue

            option_match = _OPTION_RE.match(body)
            if option_match:
                key = option_match.group("key")
                if key in _CAPTION_KEYS:
                    value = option_match.group("value")
                    value_start = option_match.start("value")
                    if not value.strip():
                        caption_state = "list"
                    else:
                        flags, end_state = _scan_yaml_quotes(
                            body[value_start:], None, new_scalar=True
                        )
                        transformed, changed = _transform_fragment(
                            body, value_start, flags, line_no
                        )
                        total += changed
                        body = transformed
                        first = value.lstrip(" \t")
                        if end_state in ('"', "'"):
                            caption_state = end_state
                        elif first.startswith(("|", ">")):
                            caption_state = "block"
                        elif first.startswith(('"', "'")):
                            caption_state = "list"
                        else:
                            caption_state = "plain"
                else:
                    caption_state = None
                out.append(body + eol)
                continue

            if caption_state is not None:
                if _ANY_OPTION_LINE_RE.match(body):
                    list_match = _LIST_ITEM_RE.match(body)
                    if list_match and caption_state not in ('"', "'"):
                        item_start = list_match.start("value")
                        flags, end_state = _scan_yaml_quotes(
                            body[item_start:], None, new_scalar=True
                        )
                        transformed, changed = _transform_fragment(
                            body, item_start, flags, line_no
                        )
                        total += changed
                        body = transformed
                        caption_state = end_state if end_state in ('"', "'") else "list"
                    elif caption_state in ('"', "'"):
                        item_start = _ANY_OPTION_LINE_RE.match(body).end("prefix")
                        flags, end_state = _scan_yaml_quotes(
                            body[item_start:], caption_state, new_scalar=False
                        )
                        transformed, changed = _transform_fragment(
                            body, item_start, flags, line_no
                        )
                        total += changed
                        body = transformed
                        caption_state = end_state if end_state in ('"', "'") else "list"
                    else:
                        item_start = _ANY_OPTION_LINE_RE.match(body).end("prefix")
                        flags = [False] * len(body[item_start:])
                        transformed, changed = _transform_fragment(
                            body, item_start, flags, line_no
                        )
                        total += changed
                        body = transformed
                    out.append(body + eol)
                    continue
            caption_state = None
            out.append(raw)
            continue

        heading_match = _HEADING_RE.match(body)
        if heading_match:
            start = heading_match.start("content")
            flags = [False] * len(body[start:])
            transformed, changed = _transform_fragment(
                body, start, flags, line_no
            )
            total += changed
            body = transformed
            out.append(body + eol)
            continue

        image_match = _IMAGE_RE.match(body)
        if image_match:
            start = image_match.start("alt")
            length = len(image_match.group("alt"))
            if length and any(
                _math_command(ch) is not None
                for ch in image_match.group("alt")
            ):
                flags = [False] * length
                transformed, changed = _transform_fragment(
                    body, start, flags, line_no, end=start + length
                )
                total += changed
                body = transformed
            out.append(body + eol)
            continue

        table_match = _TABLE_CAPTION_RE.match(body)
        if table_match:
            start = table_match.start("caption")
            end = table_match.end("caption")
            flags = [False] * (end - start)
            transformed, changed = _transform_fragment(
                body, start, flags, line_no, end=end
            )
            total += changed
            body = transformed
            out.append(body + eol)
            continue

        out.append(raw)

    return "".join(out), total


def _load_build_yml_excludes(docs_root: Path) -> List[str]:
    """Return the ``exclude:`` patterns from ``build.yml``, if present."""
    config_path = docs_root / "build.yml"
    if not config_path.is_file():
        return []
    try:
        import yaml

        cfg = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        extra = cfg.get("exclude", [])
        if isinstance(extra, list):
            return [p for p in extra if isinstance(p, str)]
    except Exception:
        logger.warning("Could not read exclude patterns from %s", config_path)
    return []


def _discover_documents(
    docs_root: Path, exclude_patterns: List[str]
) -> List[Path]:
    files: List[Path] = []
    for pattern in ("*.qmd", "*.md"):
        for path in sorted(docs_root.rglob(pattern)):
            rel = path.relative_to(docs_root).as_posix()
            if matches_exclude(rel, exclude_patterns):
                continue
            files.append(path)
    return sorted(set(files))


def normalize_label_text(docs_root: Path) -> bool:
    """Heal Unicode math letters in label-bearing text across a docs tree.

    Runs as part of the default pre-build sequence.  Returns True on success.
    """
    exclude_patterns = _load_build_yml_excludes(docs_root)
    files = _discover_documents(docs_root, exclude_patterns)
    if not files:
        logger.info("Label text: no documents to process.")
        return True

    total = 0
    modified = 0
    for qmd in files:
        try:
            original = qmd.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            logger.warning("Label text: could not read %s: %s", qmd, exc)
            continue
        healed, changed = heal_label_text(original)
        if not changed:
            continue
        try:
            qmd.write_text(healed, encoding="utf-8")
        except OSError as exc:
            logger.warning("Label text: could not write %s: %s", qmd, exc)
            continue
        total += changed
        modified += 1
        logger.info(
            "Label text: converted %d math letter(s) in %s",
            changed, qmd.relative_to(docs_root),
        )

    if modified:
        logger.info(
            "Label text: converted %d math letter(s) in %d file(s).",
            total, modified,
        )
    else:
        logger.info("Label text: no math letters in headings or captions.")
    return True
