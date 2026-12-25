"""Unit tests for the LaTeX label text normalization preprocessor."""

from __future__ import annotations

from pathlib import Path

from sdb.utils.label_text import heal_label_text, normalize_label_text


def _cell(body: str) -> str:
    return "```{python}\n" + body + "```\n"


class TestHealLabelText:
    """Text-level behavior of heal_label_text."""

    def test_figure_caption_double_quote(self) -> None:
        text = _cell('#| fig-cap: "observe(Σ, F)"\n')
        healed, changed = heal_label_text(text)
        assert healed == _cell(
            r'#| fig-cap: "observe($\\Sigma$, F)"' + "\n"
        )
        assert changed == 1

    def test_figure_caption_single_quote(self) -> None:
        text = _cell("#| fig-cap: 'observe(Σ, F)'\n")
        healed, changed = heal_label_text(text)
        assert healed == _cell(
            r"#| fig-cap: 'observe($\Sigma$, F)'" + "\n"
        )
        assert changed == 1

    def test_figure_caption_plain_scalar(self) -> None:
        text = _cell("#| fig-cap: observe(Σ, F)\n")
        healed, changed = heal_label_text(text)
        assert healed == _cell(
            r"#| fig-cap: observe($\Sigma$, F)" + "\n"
        )
        assert changed == 1

    def test_table_caption(self) -> None:
        text = _cell('#| tbl-cap: "Table Σ"\n')
        healed, changed = heal_label_text(text)
        assert healed == _cell(r'#| tbl-cap: "Table $\\Sigma$"' + "\n")
        assert changed == 1

    def test_subcaption_key(self) -> None:
        text = _cell('#| fig-subcap: "Part π"\n')
        healed, changed = heal_label_text(text)
        assert healed == _cell(r'#| fig-subcap: "Part $\\pi$"' + "\n")
        assert changed == 1

    def test_caption_list(self) -> None:
        text = _cell(
            "#| fig-cap: \n"
            '#|   - "First Σ"\n'
            '#|   - "Second π"\n'
        )
        healed, changed = heal_label_text(text)
        assert healed == _cell(
            "#| fig-cap: \n"
            r'#|   - "First $\\Sigma$"' + "\n"
            r'#|   - "Second $\\pi$"' + "\n"
        )
        assert changed == 2

    def test_caption_inline_list(self) -> None:
        text = _cell('#| fig-cap: ["First Σ", "Second π"]\n')
        healed, changed = heal_label_text(text)
        assert healed == _cell(
            r'#| fig-cap: ["First $\\Sigma$", "Second $\\pi$"]' + "\n"
        )
        assert changed == 2

    def test_caption_block_scalar(self) -> None:
        text = _cell(
            "#| fig-cap: |\n"
            "#|   First Σ\n"
            "#|   Key: Ω\n"
        )
        healed, changed = heal_label_text(text)
        assert healed == _cell(
            "#| fig-cap: |\n"
            r"#|   First $\Sigma$" + "\n"
            r"#|   Key: $\Omega$" + "\n"
        )
        assert changed == 2

    def test_math_span_gets_command_without_new_delimiters(self) -> None:
        text = _cell('#| fig-cap: "where $Σ$ enters"\n')
        healed, changed = heal_label_text(text)
        assert healed == _cell(
            r'#| fig-cap: "where $\\Sigma$ enters"' + "\n"
        )
        assert changed == 1

    def test_math_span_outside_yaml_quotes(self) -> None:
        text = _cell("#| fig-cap: where $Σ$ enters\n")
        healed, changed = heal_label_text(text)
        assert healed == _cell(r"#| fig-cap: where $\Sigma$ enters" + "\n")
        assert changed == 1

    def test_heading(self) -> None:
        text = "# The Σ value\n"
        healed, changed = heal_label_text(text)
        assert healed == r"# The $\Sigma$ value" + "\n"
        assert changed == 1

    def test_heading_math_span(self) -> None:
        text = "## Sum $Σ$\n"
        healed, changed = heal_label_text(text)
        assert healed == r"## Sum $\Sigma$" + "\n"
        assert changed == 1

    def test_markdown_image_caption(self) -> None:
        text = "![Function Σ](fig.png){#fig-x}\n"
        healed, changed = heal_label_text(text)
        assert healed == r"![Function $\Sigma$](fig.png){#fig-x}" + "\n"
        assert changed == 1

    def test_markdown_image_math_caption(self) -> None:
        text = r"![Function \(Σ\)](fig.png){#fig-x}" + "\n"
        healed, changed = heal_label_text(text)
        assert healed == r"![Function \(\Sigma\)](fig.png){#fig-x}" + "\n"
        assert changed == 1

    def test_markdown_table_caption(self) -> None:
        text = ": Caption Σ {#tbl-x}\n"
        healed, changed = heal_label_text(text)
        assert healed == r": Caption $\Sigma$ {#tbl-x}" + "\n"
        assert changed == 1

    def test_front_matter_untouched(self) -> None:
        text = '---\ntitle: "Σ"\n---\n\n# Body Σ\n'
        healed, changed = heal_label_text(text)
        assert healed == '---\ntitle: "Σ"\n---\n\n# Body $\\Sigma$\n'
        assert changed == 1

    def test_body_prose_untouched(self) -> None:
        text = "The value Σ is a coordinate.\n"
        healed, changed = heal_label_text(text)
        assert healed == text
        assert changed == 0

    def test_non_executable_fence_untouched(self) -> None:
        text = '```markdown\n#| fig-cap: "Σ"\n```\n'
        healed, changed = heal_label_text(text)
        assert healed == text
        assert changed == 0

    def test_executable_fence_processed(self) -> None:
        text = _cell('#| fig-cap: "Σ"\n')
        healed, changed = heal_label_text(text)
        assert healed == _cell(r'#| fig-cap: "$\\Sigma$"' + "\n")
        assert changed == 1

    def test_inline_code_in_heading_untouched(self) -> None:
        text = "# Code `Σ`\n"
        healed, changed = heal_label_text(text)
        assert healed == text
        assert changed == 0

    def test_link_destination_untouched(self) -> None:
        text = _cell('#| fig-cap: "See [Σ](https://example.org/Σ)"\n')
        healed, changed = heal_label_text(text)
        assert healed == _cell(
            r'#| fig-cap: "See [$\\Sigma$](https://example.org/Σ)"' + "\n"
        )
        assert changed == 1

    def test_uppercase_greek(self) -> None:
        text = _cell('#| fig-cap: "Α and Ω"\n')
        healed, changed = heal_label_text(text)
        assert healed == _cell(
            r'#| fig-cap: "$\\mathrm{A}$ and $\\Omega$"' + "\n"
        )
        assert changed == 2

    def test_crlf_preserved(self) -> None:
        text = '```{python}\r\n#| fig-cap: "Σ"\r\n```\r\n'
        healed, changed = heal_label_text(text)
        assert healed == (
            '```{python}\r\n'
            r'#| fig-cap: "$\\Sigma$"' + "\r\n"
            "```\r\n"
        )
        assert changed == 1

    def test_multiline_quoted_caption(self) -> None:
        text = _cell('#| fig-cap: "line Σ\n#|   line π"\n')
        healed, changed = heal_label_text(text)
        assert healed == _cell(
            r'#| fig-cap: "line $\\Sigma$' + "\n"
            + r'#|   line $\\pi$"' + "\n"
        )
        assert changed == 2

    def test_option_like_line_after_code_untouched(self) -> None:
        text = _cell(
            '#| label: fig-x\n'
            'code = 1\n'
            '#| fig-cap: "Σ"\n'
        )
        healed, changed = heal_label_text(text)
        assert healed == text
        assert changed == 0

    def test_idempotent(self) -> None:
        source = _cell('#| fig-cap: "observe(Σ, F)"\n')
        first = heal_label_text(source)[0]
        second, changed = heal_label_text(first)
        assert second == first
        assert changed == 0

    def test_letterlike_symbols(self) -> None:
        text = _cell('#| fig-cap: "over ℝ and ℏ"\n')
        healed, changed = heal_label_text(text)
        assert healed == _cell(
            r'#| fig-cap: "over $\\mathbb{R}$ and $\\hbar$"' + "\n"
        )
        assert changed == 2

    def test_math_alphanumeric_letters(self) -> None:
        text = _cell('#| fig-cap: "𝐀 𝛼"\n')
        healed, changed = heal_label_text(text)
        assert healed == _cell(
            r'#| fig-cap: "$\\mathbf{A}$ $\\alpha$"' + "\n"
        )
        assert changed == 2

    def test_math_alphanumeric_dotless(self) -> None:
        text = "# 𝚤 and 𝚥\n"
        healed, changed = heal_label_text(text)
        assert healed == r"# $\imath$ and $\jmath$" + "\n"
        assert changed == 2

    def test_math_alphanumeric_in_math_span(self) -> None:
        text = "# Sum $𝐀$\n"
        healed, changed = heal_label_text(text)
        assert healed == r"# Sum $\mathbf{A}$" + "\n"
        assert changed == 1

    def test_non_math_script_letters_untouched(self) -> None:
        text = "# д 한 é ı ȷ\n"
        healed, changed = heal_label_text(text)
        assert healed == text
        assert changed == 0


class TestNormalizeLabelText:
    """File-level behavior over a docs tree."""

    def _write(self, tmp_path: Path, rel: str, content: str) -> Path:
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def test_qmd_and_md_documents_processed(self, tmp_path: Path) -> None:
        self._write(tmp_path, "doc.qmd", "# Σ\n")
        self._write(tmp_path, "doc.md", "# Σ\n")
        self._write(tmp_path, "notes.txt", "# Σ\n")
        normalize_label_text(tmp_path)
        assert (tmp_path / "doc.qmd").read_text(encoding="utf-8") == (
            r"# $\Sigma$" + "\n"
        )
        assert (tmp_path / "doc.md").read_text(encoding="utf-8") == (
            r"# $\Sigma$" + "\n"
        )
        assert (tmp_path / "notes.txt").read_text(encoding="utf-8") == "# Σ\n"

    def test_system_ignored_dirs_skipped(self, tmp_path: Path) -> None:
        content = _cell('#| fig-cap: "Σ"\n')
        self._write(tmp_path, "_site/doc.qmd", content)
        self._write(tmp_path, "doc.qmd", content)
        normalize_label_text(tmp_path)
        assert (
            tmp_path / "_site/doc.qmd"
        ).read_text(encoding="utf-8") == content
        assert (tmp_path / "doc.qmd").read_text(encoding="utf-8") == _cell(
            r'#| fig-cap: "$\\Sigma$"' + "\n"
        )

    def test_nested_dirs_discovered(self, tmp_path: Path) -> None:
        self._write(tmp_path, "a/b/doc.qmd", "# Σ\n")
        normalize_label_text(tmp_path)
        assert (tmp_path / "a/b/doc.qmd").read_text(encoding="utf-8") == (
            r"# $\Sigma$" + "\n"
        )

    def test_no_documents_returns_true(self, tmp_path: Path) -> None:
        self._write(tmp_path, "readme.txt", "# Σ\n")
        assert normalize_label_text(tmp_path) is True

    def test_invalid_utf8_file_skipped(self, tmp_path: Path) -> None:
        path = tmp_path / "bad.qmd"
        path.write_bytes(b"\xff\xfe\x00")
        assert normalize_label_text(tmp_path) is True
