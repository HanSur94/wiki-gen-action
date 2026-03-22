"""Tests for wiki page generation module."""
from __future__ import annotations

import pytest

from scripts.generate import (
    batch_files,
    build_page_prompt,
    strip_invalid_mermaid,
    validate_mermaid,
)


# ---------------------------------------------------------------------------
# batch_files
# ---------------------------------------------------------------------------


class TestBatchFiles:
    """Tests for batch_files()."""

    def test_single_small_file_one_batch(self) -> None:
        """A single small file should produce exactly one batch."""
        files = {"src/main.py": "print('hello')\n"}
        batches = batch_files(files, max_chars=50_000)
        assert len(batches) == 1
        assert "src/main.py" in batches[0]

    def test_splits_into_multiple_batches(self) -> None:
        """10 files of 10k chars each with max_chars=50000 should split into 2+ batches."""
        files = {f"file_{i}.py": "x" * 10_000 for i in range(10)}
        batches = batch_files(files, max_chars=50_000)
        assert len(batches) >= 2
        # All files should be present across batches
        all_keys = set()
        for b in batches:
            all_keys.update(b.keys())
        assert all_keys == set(files.keys())

    def test_oversized_file_gets_own_batch(self) -> None:
        """One oversized file (60k) + one small file with max_chars=50000.

        The oversized file should be placed in its own batch.
        """
        files = {
            "big.py": "x" * 60_000,
            "small.py": "y" * 100,
        }
        batches = batch_files(files, max_chars=50_000)
        # The oversized file should be alone in its batch
        big_batch = [b for b in batches if "big.py" in b]
        assert len(big_batch) == 1
        assert len(big_batch[0]) == 1  # only big.py in that batch
        # small.py should also be present
        small_batch = [b for b in batches if "small.py" in b]
        assert len(small_batch) == 1


# ---------------------------------------------------------------------------
# validate_mermaid
# ---------------------------------------------------------------------------


class TestMermaidValidation:
    """Tests for validate_mermaid()."""

    def test_valid_flowchart(self) -> None:
        block = "```mermaid\nflowchart LR\n  A --> B\n```"
        assert validate_mermaid(block) is True

    def test_valid_sequence_diagram(self) -> None:
        block = "```mermaid\nsequenceDiagram\n  A->>B: Hello\n```"
        assert validate_mermaid(block) is True

    def test_no_diagram_type_keyword(self) -> None:
        """A block without a known diagram type keyword should be invalid."""
        block = "```mermaid\nA --> B\n```"
        assert validate_mermaid(block) is False

    def test_unclosed_block(self) -> None:
        """A block without closing ``` should be invalid."""
        block = "```mermaid\nflowchart LR\n  A --> B"
        assert validate_mermaid(block) is False


# ---------------------------------------------------------------------------
# strip_invalid_mermaid
# ---------------------------------------------------------------------------


class TestStripInvalidMermaid:
    """Tests for strip_invalid_mermaid()."""

    def test_keeps_valid_mermaid_block(self) -> None:
        text = "Before\n\n```mermaid\nflowchart LR\n  A --> B\n```\n\nAfter"
        result = strip_invalid_mermaid(text)
        assert "```mermaid" in result
        assert "flowchart" in result

    def test_strips_invalid_mermaid_block(self) -> None:
        """Invalid mermaid block should be removed, surrounding text kept."""
        text = "Before\n\n```mermaid\nno diagram type here\n```\n\nAfter"
        result = strip_invalid_mermaid(text)
        assert "```mermaid" not in result
        assert "Before" in result
        assert "After" in result

    def test_text_without_mermaid_unchanged(self) -> None:
        text = "Just some regular markdown text.\n\n## Section\n\nMore text."
        result = strip_invalid_mermaid(text)
        assert result == text


# ---------------------------------------------------------------------------
# build_page_prompt
# ---------------------------------------------------------------------------


class TestBuildPagePrompt:
    """Tests for build_page_prompt()."""

    def test_includes_summaries_and_source_snippets(self) -> None:
        summaries = {"src/main.py": "Entry point for the app."}
        source_snippets = {"src/main.py": "def main():\n    pass"}
        prompt = build_page_prompt(
            page_name="Home",
            page_prompt="Generate a Home page.",
            summaries=summaries,
            source_snippets=source_snippets,
            languages=["Python"],
            include_mermaid=True,
            existing_page=None,
        )
        assert "Entry point for the app." in prompt
        assert "def main():" in prompt

    def test_mermaid_false_no_instruction(self) -> None:
        """When include_mermaid=False, the prompt should NOT contain
        'Include Mermaid' instruction."""
        prompt = build_page_prompt(
            page_name="Home",
            page_prompt="Generate a Home page.",
            summaries={"a.py": "summary"},
            source_snippets={"a.py": "code"},
            languages=["Python"],
            include_mermaid=False,
            existing_page=None,
        )
        assert "include mermaid" not in prompt.lower()
