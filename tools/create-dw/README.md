# create-dw

Scaffold an independent Digital Worker project for `ai-dw-sdk`.

Latest release tag: `create-dw-v2.0.1`. Changes are listed in
[`CHANGELOG.md`](CHANGELOG.md). Releases are published to PyPI as `create-dw`
through `.github/workflows/publish-create-dw-pypi.yml`.

```bash
uvx create-dw my-dw
```

The generated project is a normal Python package that depends on the published
`ai-dw-sdk` distribution. It does not copy the SDK source, sample DW or mock services.

## Interactive wizard

```bash
create-dw my-dw
```

The wizard uses keyboard selection for:

- template: `minimal`, `event`, `flowable`, `full`;
- components;
- SDK source;
- README language.

## Non-interactive mode

```bash
create-dw my-dw \
  --template full \
  --components docker,ci,tests,lint \
  --readme-language en \
  --yes
```

Flags:

```text
--template minimal|event|flowable|full
--components docker,compose,ci,tests,lint,precommit,vscode,devcontainer,git,install
--package-name <python-package>
--dw-id <package-id>
--sdk-range ">=2.0,<3.0"
--sdk-mode package|local|vendored
--sdk-path <path-to-ai-node-sdk>
--readme-language en|vi|bilingual
--force
--no-input
--yes
--dry-run
--no-install
--no-git
```

## Defaults

Default components:

```text
tests, lint, git, install
```

Docker and CI are opt-in.

Generated `dw.yaml` keeps `llm.enabled`, `mcp.enabled` and `memory.enabled`
false with empty endpoint/model values. Enable them explicitly and provide real
endpoints before using Graphs that call LLM/MCP or process memory. No mock
endpoint is configured by default.

## Templates

| Template | Includes |
|---|---|
| `minimal` | one Node, one Graph, one test |
| `event` | minimal + suspension/resume + HITL |
| `flowable` | minimal + Flowable-compatible approval graph |
| `full` | event + Flowable + LLM + MCP + artifact + schema |

## Components

| Component | Adds |
|---|---|
| `docker` | `Dockerfile`, `.dockerignore` |
| `compose` | `docker-compose.dev.yml` with image references |
| `ci` | GitHub Actions workflow |
| `tests` | pytest unit tests |
| `lint` | Ruff + mypy config in `pyproject.toml` |
| `precommit` | `.pre-commit-config.yaml` including resource-hash check |
| `vscode` | `.vscode/settings.json`, `extensions.json` |
| `devcontainer` | `.devcontainer/devcontainer.json` |
| `git` | `git init` + install pre-commit checksum hook |
| `install` | `uv lock` / `uv sync` |

All generated projects include `scripts/hooks/pre-commit` and
`scripts/install-git-hooks.sh`. The hook runs
`uv run ai-node-service resources check --path <package>/resources`; if a prompt,
template, schema, sample or resource skill changed without syncing
the manifest, it prints a warning and blocks the commit until you run:

```bash
uv run ai-node-service resources sync --path <package>/resources
```

The hook is installed automatically when the `git` component runs. If you
create a project with `--no-git` and initialize git later, run:

```bash
bash scripts/install-git-hooks.sh
```

## SDK modes

`--sdk-mode` controls how the generated project gets the SDK. The default is
`package`; vendoring is deliberately opt-in.

| Mode | Behaviour | Use when |
|---|---|---|
| `package` | Adds `ai-dw-sdk` as a dependency. | The SDK is published (recommended default). |
| `local` | Keeps `ai-dw-sdk` as a dependency but points `uv` at a local checkout through `.dw-local-sdk` and `scripts/use-local-sdk.sh`. | Developing the SDK and a DW together. |
| `vendored` | Copies `dw_sdk` and `ai_node_service` into the project and removes the `ai-dw-sdk` dependency. | The SDK is unpublished, private, or must be fixed inside a monorepo/air-gapped build. |

### Vendored SDK mode

```bash
create-dw my-dw \
  --sdk-mode vendored \
  --sdk-path ../DW-AI-NODE-SDK \
  --template minimal
```

`--sdk-path` may point at the repository root, the `ai-node-sdk` package, or its
`src` directory.

> **Warning:** vendored mode creates a fixed SDK snapshot. The project no longer
> receives SDK updates through `uv`. Update it deliberately with
> `scripts/update-vendored-sdk.sh` and review the diff. The CLI prints this warning
> when vendored mode is selected; interactive mode asks for confirmation.

What vendored mode adds:

```text
my-dw/
├── dw_sdk/                       # SDK source copy
├── ai_node_service/              # service runtime source copy
├── THIRD_PARTY_LICENSES/
│   └── ai-dw-sdk-LICENSE
├── VENDORED_SDK.md               # source commit, version and update rules
├── scripts/update-vendored-sdk.sh
└── tests/test_vendored_sdk.py    # asserts local imports and no ai-dw-sdk dependency
```

The generated `pyproject.toml`:

- removes `ai-dw-sdk`;
- copies the SDK's runtime dependency list;
- includes `dw_sdk` and `ai_node_service` in the Hatch wheel packages;
- ignores import-sort (`I001`) for the vendored trees so they remain close to
  upstream.

Updating the copy:

```bash
bash scripts/update-vendored-sdk.sh /path/to/DW-AI-NODE-SDK
uv run pytest
```

The script also warns if the SDK's runtime dependency list has changed; update
`pyproject.toml` manually in that case. Commit `VENDORED_SDK.md` with the new source
commit and review the SDK diff as part of the project change.

## Local SDK development

```bash
create-dw my-dw \
  --sdk-mode local \
  --sdk-path ../DW-AI-NODE-SDK/ai-node-sdk
```

`--sdk-path` without `--sdk-mode` also implies `local` for compatibility with
older commands.

This writes:

```text
.dw-local-sdk
scripts/use-local-sdk.sh
```

Both are gitignored. `pyproject.toml` remains clean. Run:

```bash
bash scripts/use-local-sdk.sh
```

## Generated project

```text
my-dw/
├── pyproject.toml
├── dw.yaml
├── README.md
├── my_dw/
│   ├── main.py
│   ├── nodes/
│   ├── graphs/
│   └── resources/
└── tests/
```

Optional components add Docker/CI/dev tooling.

## Development

```bash
uv sync --all-packages
uv run pytest tools/create-dw/tests
uv run ruff check tools/create-dw
uv run mypy tools/create-dw/src --ignore-missing-imports
```
