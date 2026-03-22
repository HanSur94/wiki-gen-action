# Wiki Gen Action

Auto-generate wiki documentation for any GitHub project using the Anthropic Claude API. Language-agnostic, zero-config by default.

## Quick Start

```yaml
name: Generate Wiki
on:
  push:
    branches: [main]

concurrency:
  group: wiki-gen
  cancel-in-progress: true

jobs:
  wiki:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: HanSur94/wiki-gen-action@v1
        with:
          anthropic_api_key: ${{ secrets.ANTHROPIC_API_KEY }}
          wiki_pat: ${{ secrets.WIKI_PAT }}
```

## How It Works

1. **Discover** -- Scans the repository to detect languages, file structure, and relevant source files.
2. **Summarize (Pass 1)** -- Uses `claude-haiku-4-5` to produce concise per-file summaries for cost efficiency.
3. **Generate (Pass 2)** -- Feeds summaries into the chosen model to produce full wiki pages with Mermaid diagrams.
4. **Push** -- Publishes the generated pages directly to the GitHub wiki, or opens a pull request for review.

## Inputs

| Input | Required | Default | Description |
|---|---|---|---|
| `anthropic_api_key` | Yes | -- | Anthropic API key. |
| `wiki_pat` | Yes | -- | GitHub PAT with wiki push access (`repo` scope for classic PATs, or `contents:write` for fine-grained PATs; add `pull-requests:write` if using `push_strategy: pr`). |
| `model` | No | `claude-haiku-4-5` | Claude model for Pass 2 page generation. Pass 1 always uses `claude-haiku-4-5`. |
| `config_path` | No | `.github/docs-config.yml` | Path to docs config file. If the file does not exist, auto-discovery runs. |
| `dry_run` | No | `false` | Generate pages without pushing to wiki. |
| `push_strategy` | No | `direct` | How to push wiki updates: `direct` (push to wiki repo) or `pr` (commit wiki files to a docs branch and open a PR for review). |
| `auto_merge` | No | `false` | Auto-merge wiki update PRs via `gh pr merge --auto` (only with `push_strategy: pr`). Requires branch protection to allow auto-merge. |

## Outputs

| Output | Description |
|---|---|
| `pages_updated` | Number of wiki pages successfully written. |
| `pages_failed` | Number of wiki pages that failed generation. |
| `wiki_commit_sha` | Git SHA of the wiki commit (empty on dry run or when there are no changes). |

## Configuration

Drop a `.github/docs-config.yml` into your repository to customize behavior. If the file is absent, the action auto-discovers source files and uses sensible defaults.

```yaml
# .github/docs-config.yml
model: claude-sonnet-4-20250514
max_chars_per_file: 8000
include_mermaid: true

source_dirs:
  - src
  - lib

exclude:
  - "**/*.test.ts"
  - "vendor/**"

pages:
  - Home
  - Installation
  - Architecture
  - API-Reference
  - Configuration

extra_pages:
  - title: Deployment
    prompt: "Generate a Deployment guide covering Docker, Kubernetes, and bare-metal setups."
```

## License

[MIT](LICENSE)
