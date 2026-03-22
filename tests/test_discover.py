"""Tests for file discovery module."""
import os
from pathlib import Path

import pytest

from scripts.discover import (
    DEFAULT_MAX_DEPTH,
    EXCLUDED_DIRS,
    SOURCE_EXTENSIONS,
    is_text_file,
    walk_source_files,
)


# ---------------------------------------------------------------------------
# is_text_file
# ---------------------------------------------------------------------------


class TestIsTextFile:
    """Tests for is_text_file()."""

    def test_python_file_passes(self, tmp_path: Path) -> None:
        f = tmp_path / "hello.py"
        f.write_text("print('hello')\n")
        assert is_text_file(f) is True

    def test_javascript_file_passes(self, tmp_path: Path) -> None:
        f = tmp_path / "app.js"
        f.write_text("console.log('hi');\n")
        assert is_text_file(f) is True

    def test_typescript_file_passes(self, tmp_path: Path) -> None:
        f = tmp_path / "app.ts"
        f.write_text("const x: number = 1;\n")
        assert is_text_file(f) is True

    def test_binary_file_fails(self, tmp_path: Path) -> None:
        """A file with null bytes in the first 8KB should be rejected."""
        f = tmp_path / "image.py"  # even with .py extension
        f.write_bytes(b"\x00\x01\x02\x03" * 100)
        assert is_text_file(f) is False

    def test_large_file_fails(self, tmp_path: Path) -> None:
        """Files larger than 100KB should be rejected."""
        f = tmp_path / "big.py"
        f.write_text("x" * 200_000)
        assert is_text_file(f) is False

    def test_unknown_extension_fails(self, tmp_path: Path) -> None:
        """Files with extensions not in SOURCE_EXTENSIONS should fail."""
        f = tmp_path / "data.xyz"
        f.write_text("some data\n")
        assert is_text_file(f) is False

    def test_symlink_fails(self, tmp_path: Path) -> None:
        """Symlinks should be rejected."""
        target = tmp_path / "real.py"
        target.write_text("print('real')\n")
        link = tmp_path / "link.py"
        link.symlink_to(target)
        assert is_text_file(link) is False

    def test_env_example_passes(self, tmp_path: Path) -> None:
        """.env.example files should be accepted even though .example is not
        in SOURCE_EXTENSIONS."""
        f = tmp_path / ".env.example"
        f.write_text("SECRET_KEY=changeme\n")
        assert is_text_file(f) is True

    def test_nonexistent_file_fails(self, tmp_path: Path) -> None:
        f = tmp_path / "ghost.py"
        assert is_text_file(f) is False

    def test_markdown_file_passes(self, tmp_path: Path) -> None:
        f = tmp_path / "README.md"
        f.write_text("# Hello\n")
        assert is_text_file(f) is True

    def test_yaml_file_passes(self, tmp_path: Path) -> None:
        f = tmp_path / "config.yml"
        f.write_text("key: value\n")
        assert is_text_file(f) is True


# ---------------------------------------------------------------------------
# walk_source_files
# ---------------------------------------------------------------------------


class TestWalkSourceFiles:
    """Tests for walk_source_files()."""

    def _make_file(self, path: Path, content: str = "# placeholder\n") -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return path

    def test_finds_python_files(self, tmp_path: Path) -> None:
        self._make_file(tmp_path / "main.py")
        self._make_file(tmp_path / "pkg" / "util.py")
        result = walk_source_files(tmp_path)
        names = {p.name for p in result}
        assert "main.py" in names
        assert "util.py" in names

    def test_excludes_node_modules(self, tmp_path: Path) -> None:
        self._make_file(tmp_path / "app.js")
        self._make_file(tmp_path / "node_modules" / "pkg" / "index.js")
        result = walk_source_files(tmp_path)
        for p in result:
            rel = p.relative_to(tmp_path)
            assert "node_modules" not in rel.parts

    def test_excludes_git_dir(self, tmp_path: Path) -> None:
        self._make_file(tmp_path / "main.py")
        self._make_file(tmp_path / ".git" / "config")
        result = walk_source_files(tmp_path)
        paths_str = [str(p) for p in result]
        for p in paths_str:
            assert ".git" not in Path(p).parts

    def test_respects_max_depth(self, tmp_path: Path) -> None:
        """Files deeper than max_depth should be excluded."""
        self._make_file(tmp_path / "a.py")
        self._make_file(tmp_path / "d1" / "b.py")
        self._make_file(tmp_path / "d1" / "d2" / "c.py")
        self._make_file(tmp_path / "d1" / "d2" / "d3" / "d.py")

        result = walk_source_files(tmp_path, max_depth=2)
        names = {p.name for p in result}
        assert "a.py" in names
        assert "b.py" in names
        assert "c.py" in names
        assert "d.py" not in names

    def test_default_max_depth_is_10(self) -> None:
        assert DEFAULT_MAX_DEPTH == 10

    def test_respects_source_dirs(self, tmp_path: Path) -> None:
        """When source_dirs is provided, only those subdirectories are walked."""
        self._make_file(tmp_path / "src" / "app.py")
        self._make_file(tmp_path / "lib" / "util.py")
        self._make_file(tmp_path / "other" / "stuff.py")

        result = walk_source_files(tmp_path, source_dirs=["src", "lib"])
        names = {p.name for p in result}
        assert "app.py" in names
        assert "util.py" in names
        assert "stuff.py" not in names

    def test_respects_exclude_patterns(self, tmp_path: Path) -> None:
        """Exclude patterns (fnmatch style) should filter out matching files."""
        self._make_file(tmp_path / "main.py")
        self._make_file(tmp_path / "test_main.py")
        self._make_file(tmp_path / "conftest.py")

        result = walk_source_files(tmp_path, exclude_patterns=["test_*"])
        names = {p.name for p in result}
        assert "main.py" in names
        assert "conftest.py" in names
        assert "test_main.py" not in names

    def test_returns_sorted_paths(self, tmp_path: Path) -> None:
        self._make_file(tmp_path / "z.py")
        self._make_file(tmp_path / "a.py")
        self._make_file(tmp_path / "m.py")
        result = walk_source_files(tmp_path)
        assert result == sorted(result)

    def test_excludes_pycache(self, tmp_path: Path) -> None:
        self._make_file(tmp_path / "mod.py")
        self._make_file(tmp_path / "__pycache__" / "mod.cpython-312.pyc")
        result = walk_source_files(tmp_path)
        paths_str = [str(p) for p in result]
        for p in paths_str:
            assert "__pycache__" not in p

    def test_empty_directory(self, tmp_path: Path) -> None:
        result = walk_source_files(tmp_path)
        assert result == []
