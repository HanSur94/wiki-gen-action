"""File discovery module for wiki-gen-action.

Walks the repository tree, filters files, detects languages, and
auto-discovers which wiki pages should be generated.
"""
from __future__ import annotations

import fnmatch
import json
import os
import sys
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SOURCE_EXTENSIONS: set[str] = {
    ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx",
    ".java", ".go", ".rs", ".rb",
    ".cpp", ".cc", ".cxx", ".h", ".hpp", ".c",
    ".cs",
    ".m", ".swift", ".kt", ".kts", ".php",
    ".md", ".yml", ".yaml", ".json", ".toml", ".cfg", ".ini",
    ".sh", ".bat", ".ps1",
    ".sql",
    ".html", ".css", ".scss",
    ".r", ".R", ".jl",
}

EXCLUDED_DIRS: set[str] = {
    ".git",
    "node_modules",
    "__pycache__",
    ".tox",
    ".venv",
    "venv",
    ".eggs",
    "dist",
    "build",
    ".mypy_cache",
}

LANG_MAP: dict[str, str] = {
    ".py": "Python",
    ".js": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".java": "Java",
    ".go": "Go",
    ".rs": "Rust",
    ".rb": "Ruby",
    ".cpp": "C++",
    ".cc": "C++",
    ".cxx": "C++",
    ".h": "C++",
    ".hpp": "C++",
    ".c": "C",
    ".cs": "C#",
    ".m": "MATLAB/Objective-C",
    ".swift": "Swift",
    ".kt": "Kotlin",
    ".kts": "Kotlin",
    ".php": "PHP",
}

SECURITY_KEYWORDS: list[str] = [
    "security",
    "auth",
    "permissions",
    "rbac",
    "acl",
    "crypto",
    "encrypt",
    "sanitiz",
    "validat",
]

MAX_FILE_SIZE: int = 100_000  # 100 KB
DEFAULT_MAX_DEPTH: int = 10
DEFAULT_MAX_CHARS_PER_FILE: int = 6000


# ---------------------------------------------------------------------------
# File filtering
# ---------------------------------------------------------------------------


def is_text_file(path: Path) -> bool:
    """Return True if *path* should be included in discovery.

    Checks (in order):
    1. Path must exist and not be a symlink.
    2. Extension must be in SOURCE_EXTENSIONS **or** the filename must be
       ``.env.example``.
    3. File size must be <= MAX_FILE_SIZE.
    4. The first 8 KB must contain no null bytes (binary check).
    """
    if not path.exists():
        return False

    if path.is_symlink():
        return False

    # Extension / special-name check
    if path.name == ".env.example":
        pass  # allowed regardless of extension
    elif path.suffix.lower() not in SOURCE_EXTENSIONS:
        return False

    # Size check
    try:
        if path.stat().st_size > MAX_FILE_SIZE:
            return False
    except OSError:
        return False

    # Binary check – look for null bytes in the first 8 KB
    try:
        chunk = path.read_bytes()[:8192]
        if b"\x00" in chunk:
            return False
    except OSError:
        return False

    return True


# ---------------------------------------------------------------------------
# Tree walking
# ---------------------------------------------------------------------------


def walk_source_files(
    root: Path,
    source_dirs: list[str] | None = None,
    exclude_patterns: list[str] | None = None,
    max_depth: int = DEFAULT_MAX_DEPTH,
) -> list[Path]:
    """Walk *root* and return a sorted list of source-file Paths.

    Parameters
    ----------
    root:
        Repository root directory.
    source_dirs:
        If given, only these immediate subdirectories of *root* are walked.
    exclude_patterns:
        ``fnmatch``-style patterns applied to file *names*; matching files
        are excluded.
    max_depth:
        Maximum directory depth relative to *root* (0 = root itself).
    """
    root = Path(root).resolve()
    collected: list[Path] = []
    exclude_patterns = exclude_patterns or []

    # Determine starting points
    if source_dirs:
        starts = [root / d for d in source_dirs if (root / d).is_dir()]
    else:
        starts = [root]

    for start in starts:
        for dirpath, dirnames, filenames in os.walk(start):
            dp = Path(dirpath)

            # Depth check: depth is number of parts between root and dirpath
            try:
                rel = dp.relative_to(root)
            except ValueError:
                continue
            depth = len(rel.parts)
            if depth > max_depth:
                # Don't descend further
                dirnames.clear()
                continue

            # Prune excluded directories (in-place to prevent os.walk descent)
            dirnames[:] = [
                d for d in dirnames if d not in EXCLUDED_DIRS
            ]

            for fname in filenames:
                # Apply exclude patterns
                if any(fnmatch.fnmatch(fname, pat) for pat in exclude_patterns):
                    continue

                fpath = dp / fname
                if is_text_file(fpath):
                    collected.append(fpath)

    collected.sort()
    return collected


# ---------------------------------------------------------------------------
# Language detection
# ---------------------------------------------------------------------------


def detect_languages(files: list[Path]) -> list[str]:
    """Return a sorted list of unique language names found in *files*."""
    langs: set[str] = set()
    for f in files:
        lang = LANG_MAP.get(f.suffix.lower()) or LANG_MAP.get(f.suffix)
        if lang:
            langs.add(lang)
    return sorted(langs)


# ---------------------------------------------------------------------------
# Page auto-discovery
# ---------------------------------------------------------------------------


def discover_pages(
    root: Path,
    files: list[Path],
    languages: list[str],
) -> list[dict[str, Any]]:
    """Return a list of page descriptors based on repo structure.

    Always generated: Home, Installation, FAQ, Troubleshooting.
    Conditional pages are added when relevant directories / files exist.
    """
    root = Path(root).resolve()
    pages: list[dict[str, Any]] = []

    # --- Always-present pages ---
    pages.append({"slug": "Home", "title": "Home", "reason": "always"})
    pages.append({"slug": "Installation", "title": "Installation", "reason": "always"})
    pages.append({"slug": "FAQ", "title": "FAQ", "reason": "always"})
    pages.append({"slug": "Troubleshooting", "title": "Troubleshooting", "reason": "always"})

    # --- Conditional: Architecture ---
    if (root / "src").is_dir() or (root / "lib").is_dir():
        pages.append({"slug": "Architecture", "title": "Architecture", "reason": "src/ or lib/ directory detected"})

    # --- Conditional: API-Reference ---
    code_extensions = {
        ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".java", ".go", ".rs",
        ".rb", ".cpp", ".cc", ".cxx", ".h", ".hpp", ".c", ".cs", ".m",
        ".swift", ".kt", ".kts", ".php",
    }
    has_code = any(f.suffix.lower() in code_extensions for f in files)
    if has_code:
        pages.append({"slug": "API-Reference", "title": "API Reference", "reason": "code files detected"})

    # --- Conditional: Configuration ---
    config_extensions = {".yml", ".yaml", ".json", ".toml", ".cfg", ".ini"}
    has_config = any(f.suffix.lower() in config_extensions for f in files)
    if has_config:
        pages.append({"slug": "Configuration", "title": "Configuration", "reason": "config files detected"})

    # --- Conditional: Security ---
    has_security = False
    for f in files:
        try:
            text = f.read_text(errors="replace")[:DEFAULT_MAX_CHARS_PER_FILE]
        except OSError:
            continue
        text_lower = text.lower()
        if any(kw in text_lower for kw in SECURITY_KEYWORDS):
            has_security = True
            break
    if has_security:
        pages.append({"slug": "Security", "title": "Security", "reason": "security-related keywords detected"})

    # --- Conditional: Examples ---
    if (root / "examples").is_dir():
        pages.append({"slug": "Examples", "title": "Examples", "reason": "examples/ directory detected"})

    return pages


# ---------------------------------------------------------------------------
# Config helpers
# ---------------------------------------------------------------------------


def load_config(config_path: str | Path) -> dict[str, Any] | None:
    """Load a YAML config file.  Returns ``None`` when the file is missing."""
    try:
        import yaml  # type: ignore[import-untyped]
    except ImportError:
        return None

    p = Path(config_path)
    if not p.is_file():
        return None

    try:
        with p.open() as fh:
            data = yaml.safe_load(fh)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def resolve_glob_sources(root: Path, sources: list[str]) -> list[Path]:
    """Resolve a list of glob patterns / directory paths to files."""
    root = Path(root).resolve()
    result: list[Path] = []
    for pattern in sources:
        target = root / pattern
        if target.is_dir():
            result.extend(walk_source_files(target))
        else:
            for match in sorted(root.glob(pattern)):
                if match.is_file() and is_text_file(match):
                    result.append(match)
    return sorted(set(result))


def merge_config_with_discovery(
    config: dict[str, Any],
    auto_pages: list[dict[str, Any]],
    root: Path,
) -> list[dict[str, Any]]:
    """Merge user config with auto-discovered pages.

    Rules:
    - If ``pages`` is present in *config*, use **only** those pages (no
      auto-discovery).
    - ``extra_pages`` in *config* are always appended.  If an extra page has
      the same slug as an existing page, the explicit one wins.
    """
    # If the user specifies explicit pages, use those exclusively
    if "pages" in config:
        pages = [
            {"slug": p.get("slug", p.get("title", "")), "title": p.get("title", p.get("slug", "")), "reason": "config"}
            for p in config["pages"]
        ]
    else:
        pages = list(auto_pages)

    # Merge extra_pages (explicit wins on slug conflict)
    extra = config.get("extra_pages", [])
    existing_slugs = {p["slug"] for p in pages}
    for ep in extra:
        slug = ep.get("slug", ep.get("title", ""))
        title = ep.get("title", ep.get("slug", ""))
        if slug in existing_slugs:
            # Replace the existing entry
            pages = [p if p["slug"] != slug else {"slug": slug, "title": title, "reason": "extra_page (override)"} for p in pages]
        else:
            pages.append({"slug": slug, "title": title, "reason": "extra_page"})

    return pages


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------


def main() -> None:
    """Entry point: discover files, detect languages, build page list,
    and write ``wiki/_discovery.json``."""
    workspace = os.environ.get("GITHUB_WORKSPACE", ".")
    config_path = os.environ.get("INPUT_CONFIG_PATH", ".github/docs-config.yml")

    root = Path(workspace).resolve()

    # Load optional config
    cfg = load_config(root / config_path)

    # Discover source files
    source_dirs = None
    exclude_patterns = None
    if cfg:
        source_dirs = cfg.get("source_dirs")
        exclude_patterns = cfg.get("exclude_patterns")

    files = walk_source_files(
        root,
        source_dirs=source_dirs,
        exclude_patterns=exclude_patterns,
    )

    # Detect languages
    languages = detect_languages(files)

    # Auto-discover pages
    auto_pages = discover_pages(root, files, languages)

    # Merge with config if present
    if cfg:
        pages = merge_config_with_discovery(cfg, auto_pages, root)
    else:
        pages = auto_pages

    # Build output
    discovery = {
        "root": str(root),
        "files": [str(f) for f in files],
        "languages": languages,
        "pages": pages,
    }

    # Write discovery JSON
    out_dir = root / "wiki"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / "_discovery.json"
    out_file.write_text(json.dumps(discovery, indent=2) + "\n")

    print(f"[discover] Found {len(files)} source files across {len(languages)} language(s)")
    print(f"[discover] Will generate {len(pages)} wiki page(s)")
    print(f"[discover] Discovery written to {out_file}")


if __name__ == "__main__":
    main()
