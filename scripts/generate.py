"""Two-pass wiki page generation using Claude API.

Pass 1 (summarize): Uses Claude Haiku to produce per-file summaries of every
source file in the repository, batched to stay within token limits.

Pass 2 (generate): Uses the configured Claude model to generate each wiki
page, informed by the summaries and key source snippets.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

PASS1_MODEL: str = "claude-haiku-4-5"
MAX_RETRIES: int = 2
TIMEOUT: int = 120
MAX_BATCH_CHARS: int = 50_000

MERMAID_DIAGRAM_TYPES: set[str] = {
    "graph",
    "flowchart",
    "sequenceDiagram",
    "classDiagram",
    "stateDiagram",
    "erDiagram",
    "gantt",
    "pie",
    "gitgraph",
}

REFUSAL_PATTERNS: re.Pattern[str] = re.compile(
    r"^(I'm sorry|I cannot|I can't|I am unable|I'm not able|I apologize|"
    r"As an AI|I don't have access|Unfortunately, I)",
    re.IGNORECASE | re.MULTILINE,
)

MERMAID_BLOCK_RE: re.Pattern[str] = re.compile(
    r"```mermaid\s*\n(.*?)```",
    re.DOTALL,
)


# ---------------------------------------------------------------------------
# batch_files
# ---------------------------------------------------------------------------


def batch_files(
    file_contents: dict[str, str],
    max_chars: int = MAX_BATCH_CHARS,
) -> list[dict[str, str]]:
    """Group files into batches fitting within *max_chars*.

    Files whose content exceeds *max_chars* on their own are placed in a
    dedicated single-file batch.
    """
    batches: list[dict[str, str]] = []
    current_batch: dict[str, str] = {}
    current_size: int = 0

    for path, content in file_contents.items():
        file_size = len(content)

        # Oversized file → its own batch
        if file_size > max_chars:
            # Flush current batch first if non-empty
            if current_batch:
                batches.append(current_batch)
                current_batch = {}
                current_size = 0
            batches.append({path: content})
            continue

        # Would adding this file exceed the limit?
        if current_size + file_size > max_chars and current_batch:
            batches.append(current_batch)
            current_batch = {}
            current_size = 0

        current_batch[path] = content
        current_size += file_size

    # Don't forget the last batch
    if current_batch:
        batches.append(current_batch)

    return batches


# ---------------------------------------------------------------------------
# Mermaid validation
# ---------------------------------------------------------------------------


def validate_mermaid(block: str) -> bool:
    """Check if a mermaid code block is well-formed.

    Requirements:
    - Has opening ``\\`\\`\\`mermaid`` and closing ``\\`\\`\\``` fences.
    - The first non-empty content line contains a known diagram type keyword.
    """
    # Must have opening and closing fences
    if not block.strip().startswith("```mermaid"):
        return False
    if not block.strip().endswith("```"):
        return False

    # The opening and closing ``` must be different occurrences
    stripped = block.strip()
    # Remove the opening fence
    inner = stripped[len("```mermaid"):].strip()
    # Must end with ``` and have content before it
    if not inner.endswith("```"):
        return False
    inner = inner[: -len("```")].strip()

    if not inner:
        return False

    # First non-empty line must contain a diagram type keyword
    first_line = inner.split("\n")[0].strip()
    return any(dt in first_line for dt in MERMAID_DIAGRAM_TYPES)


def strip_invalid_mermaid(text: str) -> str:
    """Remove invalid mermaid blocks from *text*, keeping surrounding text.

    Valid blocks are left intact.  Uses reversed iteration to preserve
    string positions when removing blocks.
    """
    matches = list(MERMAID_BLOCK_RE.finditer(text))
    if not matches:
        return text

    # Process in reverse order to keep positions stable
    result = text
    for match in reversed(matches):
        full_block = match.group(0)
        # Reconstruct the full fenced block for validation
        fenced = "```mermaid\n" + match.group(1) + "```"
        if not validate_mermaid(fenced):
            result = result[: match.start()] + result[match.end() :]

    return result


# ---------------------------------------------------------------------------
# Prompt building
# ---------------------------------------------------------------------------


def build_page_prompt(
    page_name: str,
    page_prompt: str,
    summaries: dict[str, str],
    source_snippets: dict[str, str],
    languages: list[str],
    include_mermaid: bool,
    existing_page: str | None,
) -> str:
    """Build the full prompt for generating a single wiki page.

    Parameters
    ----------
    page_name:
        The slug / title of the page (e.g. ``"Home"``).
    page_prompt:
        The page-specific instruction (already has ``{languages}`` and
        ``{mermaid_instruction}`` substituted).
    summaries:
        Mapping of file path -> one-paragraph summary from Pass 1.
    source_snippets:
        Mapping of file path -> truncated source code.
    languages:
        Detected project languages.
    include_mermaid:
        Whether to add Mermaid diagram instructions.
    existing_page:
        Previous version of this wiki page (for style reference), or None.
    """
    parts: list[str] = []

    # Page instruction
    parts.append(page_prompt)

    # Mermaid instruction (only when enabled)
    if include_mermaid:
        parts.append(
            "\nInclude Mermaid diagrams where they help illustrate "
            "architecture, data flow, or relationships. Use fenced "
            "```mermaid blocks with a valid diagram type on the first line."
        )

    # File summaries
    if summaries:
        parts.append("\n\n## File Summaries\n")
        for fpath, summary in sorted(summaries.items()):
            parts.append(f"### {fpath}\n{summary}\n")

    # Key source files
    if source_snippets:
        parts.append("\n\n## Key Source Files\n")
        for fpath, snippet in sorted(source_snippets.items()):
            parts.append(f"### {fpath}\n```\n{snippet}\n```\n")

    # Existing page for style reference
    if existing_page:
        parts.append(
            "\n\n## Existing Page (for style reference)\n"
            "Use this as a style reference for tone and formatting, "
            "but update the content based on the current codebase.\n\n"
            f"{existing_page}\n"
        )

    return "\n".join(parts)


# ---------------------------------------------------------------------------
# API helpers
# ---------------------------------------------------------------------------


def get_client() -> Any:
    """Create an Anthropic client from the ``ANTHROPIC_API_KEY`` env var."""
    try:
        import anthropic
    except ImportError:
        print("[generate] ERROR: 'anthropic' package not installed", file=sys.stderr)
        sys.exit(1)

    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        print("[generate] ERROR: ANTHROPIC_API_KEY not set", file=sys.stderr)
        sys.exit(1)

    return anthropic.Anthropic(api_key=api_key, timeout=TIMEOUT)


def call_api(
    client: Any,
    prompt: str,
    model: str,
    max_tokens: int = 8000,
) -> tuple[str | None, int, int]:
    """Call Claude API with retry and exponential backoff.

    Returns
    -------
    tuple of (response_text | None, input_tokens, output_tokens)
    """
    last_error: Exception | None = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            response = client.messages.create(
                model=model,
                max_tokens=max_tokens,
                messages=[{"role": "user", "content": prompt}],
            )

            text = response.content[0].text if response.content else ""
            input_tokens = response.usage.input_tokens
            output_tokens = response.usage.output_tokens

            # Warn if the response was cut short
            if response.stop_reason != "end_turn":
                print(
                    f"[generate] WARNING: stop_reason={response.stop_reason} "
                    f"(model may have been cut off)",
                    file=sys.stderr,
                )

            # Check for refusal patterns
            if REFUSAL_PATTERNS.search(text):
                print(
                    "[generate] WARNING: Response may contain a refusal",
                    file=sys.stderr,
                )

            return text, input_tokens, output_tokens

        except Exception as exc:
            last_error = exc
            if attempt < MAX_RETRIES:
                wait = 2 ** (attempt + 1)
                print(
                    f"[generate] API error (attempt {attempt + 1}/{MAX_RETRIES + 1}): "
                    f"{exc!r}. Retrying in {wait}s...",
                    file=sys.stderr,
                )
                time.sleep(wait)
            else:
                print(
                    f"[generate] API error after {MAX_RETRIES + 1} attempts: {exc!r}",
                    file=sys.stderr,
                )

    return None, 0, 0


# ---------------------------------------------------------------------------
# Pass 1: Summarize
# ---------------------------------------------------------------------------


def pass1_summarize(
    client: Any,
    root: str,
    files: list[str],
    max_chars_per_file: int,
) -> dict[str, str]:
    """Read all source files (truncated), batch them, and call Claude Haiku
    to produce per-file summaries.

    Returns a dict of relative-path -> summary paragraph.
    """
    root_path = Path(root)

    # Read and truncate all files
    file_contents: dict[str, str] = {}
    for fpath in files:
        try:
            text = Path(fpath).read_text(errors="replace")[:max_chars_per_file]
            rel = str(Path(fpath).relative_to(root_path))
            file_contents[rel] = text
        except (OSError, ValueError) as exc:
            print(f"[generate] WARNING: Could not read {fpath}: {exc}", file=sys.stderr)

    if not file_contents:
        print("[generate] WARNING: No source files could be read", file=sys.stderr)
        return {}

    batches = batch_files(file_contents)
    print(f"[generate] Pass 1: summarising {len(file_contents)} files in {len(batches)} batch(es)")

    summaries: dict[str, str] = {}
    total_input = 0
    total_output = 0

    for i, batch in enumerate(batches, 1):
        # Build prompt for this batch
        prompt_parts = [
            "Summarise each of the following source files in one concise paragraph. "
            "Focus on what the file does, its key classes/functions, and how it fits "
            "into the project.\n\n"
            "Format your response as:\n"
            "## filepath\nSummary paragraph.\n\n"
            "Here are the files:\n"
        ]
        for rel_path, content in batch.items():
            prompt_parts.append(f"\n## {rel_path}\n```\n{content}\n```\n")

        prompt = "\n".join(prompt_parts)
        text, inp, out = call_api(client, prompt, PASS1_MODEL)
        total_input += inp
        total_output += out

        if text:
            # Parse response by ## headings
            current_file: str | None = None
            current_lines: list[str] = []
            for line in text.split("\n"):
                if line.startswith("## "):
                    if current_file and current_lines:
                        summaries[current_file] = "\n".join(current_lines).strip()
                    current_file = line[3:].strip()
                    current_lines = []
                else:
                    current_lines.append(line)
            # Last file
            if current_file and current_lines:
                summaries[current_file] = "\n".join(current_lines).strip()

        print(f"[generate] Pass 1 batch {i}/{len(batches)}: {inp} in / {out} out tokens")

    print(f"[generate] Pass 1 total: {total_input} in / {total_output} out tokens")
    return summaries


# ---------------------------------------------------------------------------
# Pass 2: Generate pages
# ---------------------------------------------------------------------------


def load_default_prompts(action_path: str) -> dict[str, str]:
    """Load ``defaults/prompts.yml`` via PyYAML.

    Parameters
    ----------
    action_path:
        Path to the action's root directory (where ``defaults/`` lives).
    """
    import yaml  # type: ignore[import-untyped]

    prompts_file = Path(action_path) / "defaults" / "prompts.yml"
    if not prompts_file.is_file():
        print(f"[generate] WARNING: {prompts_file} not found", file=sys.stderr)
        return {}

    with prompts_file.open() as fh:
        data = yaml.safe_load(fh)

    return data if isinstance(data, dict) else {}


def pass2_generate(
    client: Any,
    root: str,
    pages: list[dict[str, Any]],
    summaries: dict[str, str],
    languages: list[str],
    include_mermaid: bool,
    model: str,
    max_chars_per_file: int,
    action_path: str,
) -> tuple[int, int]:
    """Generate each wiki page.

    Returns (updated_count, failed_count).
    """
    root_path = Path(root)
    wiki_dir = root_path / "wiki"
    wiki_dir.mkdir(parents=True, exist_ok=True)

    default_prompts = load_default_prompts(action_path)
    lang_str = ", ".join(languages) if languages else "not detected"

    mermaid_instruction = (
        "Include Mermaid diagrams where they help illustrate architecture, "
        "data flow, or relationships. Use fenced ```mermaid blocks with a "
        "valid diagram type on the first line."
        if include_mermaid
        else ""
    )

    updated = 0
    failed = 0
    total_input = 0
    total_output = 0

    for page in pages:
        slug = page.get("slug", "")
        title = page.get("title", slug)
        if not slug:
            print("[generate] WARNING: page with empty slug, skipping", file=sys.stderr)
            failed += 1
            continue

        # Get the page prompt template
        page_prompt_template = page.get("prompt") or default_prompts.get(slug, "")
        if not page_prompt_template:
            page_prompt_template = (
                f"Generate a {title} page for this project's wiki.\n\n"
                f"Languages: {{languages}}\n\n"
                f"{{mermaid_instruction}}\n\n"
                f"Output ONLY the markdown."
            )

        # Substitute template variables
        page_prompt = page_prompt_template.replace(
            "{languages}", lang_str
        ).replace("{mermaid_instruction}", mermaid_instruction)

        # Read source files relevant to this page (use all for now)
        source_snippets: dict[str, str] = {}
        # Pick up to 10 most relevant files (by summary length as proxy)
        sorted_files = sorted(
            summaries.keys(),
            key=lambda k: len(summaries.get(k, "")),
            reverse=True,
        )[:10]

        for rel_path in sorted_files:
            full_path = root_path / rel_path
            try:
                content = full_path.read_text(errors="replace")[:max_chars_per_file]
                source_snippets[rel_path] = content
            except OSError:
                pass

        # Check for existing page
        existing_page: str | None = None
        page_file = wiki_dir / f"{slug}.md"
        if page_file.is_file():
            try:
                existing_page = page_file.read_text(errors="replace")
            except OSError:
                pass

        # Build full prompt
        prompt = build_page_prompt(
            page_name=slug,
            page_prompt=page_prompt,
            summaries=summaries,
            source_snippets=source_snippets,
            languages=languages,
            include_mermaid=include_mermaid,
            existing_page=existing_page,
        )

        print(f"[generate] Pass 2: generating {slug}...")
        text, inp, out = call_api(client, prompt, model)
        total_input += inp
        total_output += out

        if text:
            # Validate mermaid blocks if enabled
            if include_mermaid:
                text = strip_invalid_mermaid(text)

            page_file.write_text(text + "\n")
            updated += 1
            print(f"[generate]   {slug}: OK ({inp} in / {out} out tokens)")
        else:
            failed += 1
            print(f"[generate]   {slug}: FAILED", file=sys.stderr)

    print(
        f"[generate] Pass 2 total: {total_input} in / {total_output} out tokens, "
        f"{updated} updated, {failed} failed"
    )
    return updated, failed


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def main() -> None:
    """Entry point for wiki generation.

    Reads environment variables, loads ``_discovery.json``, runs both passes,
    writes ``GITHUB_OUTPUT``, and cleans up.
    """
    workspace = os.environ.get("GITHUB_WORKSPACE", ".")
    root = Path(workspace).resolve()
    model = os.environ.get("INPUT_MODEL", "claude-haiku-4-5")
    action_path = os.environ.get("GITHUB_ACTION_PATH", str(Path(__file__).resolve().parent.parent))

    # Load discovery data
    discovery_file = root / "wiki" / "_discovery.json"
    if not discovery_file.is_file():
        print("[generate] ERROR: wiki/_discovery.json not found. Run discover.py first.", file=sys.stderr)
        sys.exit(1)

    with discovery_file.open() as fh:
        discovery = json.load(fh)

    disc_root = discovery.get("root", str(root))
    languages = discovery.get("languages", [])
    pages = discovery.get("pages", [])
    files = discovery.get("files", [])
    max_chars_per_file = discovery.get("max_chars_per_file", 6000)
    include_mermaid = discovery.get("include_mermaid", True)

    if not pages:
        print("[generate] ERROR: No pages to generate", file=sys.stderr)
        sys.exit(1)

    print(f"[generate] Root: {disc_root}")
    print(f"[generate] Languages: {', '.join(languages) or 'none detected'}")
    print(f"[generate] Pages to generate: {len(pages)}")
    print(f"[generate] Source files: {len(files)}")
    print(f"[generate] Include Mermaid: {include_mermaid}")

    # Create API client
    client = get_client()

    # Pass 1: Summarize
    summaries = pass1_summarize(client, disc_root, files, max_chars_per_file)

    # Pass 2: Generate pages
    updated, failed = pass2_generate(
        client=client,
        root=disc_root,
        pages=pages,
        summaries=summaries,
        languages=languages,
        include_mermaid=include_mermaid,
        model=model,
        max_chars_per_file=max_chars_per_file,
        action_path=action_path,
    )

    # Write GITHUB_OUTPUT
    output_file = os.environ.get("GITHUB_OUTPUT")
    if output_file:
        with open(output_file, "a") as fh:
            fh.write(f"pages_updated={updated}\n")
            fh.write(f"pages_failed={failed}\n")

    # Clean up discovery file
    try:
        discovery_file.unlink()
        print("[generate] Cleaned up _discovery.json")
    except OSError:
        pass

    if updated == 0:
        print("[generate] ERROR: Zero pages succeeded", file=sys.stderr)
        sys.exit(1)

    print(f"[generate] Done: {updated} page(s) updated, {failed} failed")


if __name__ == "__main__":
    main()
