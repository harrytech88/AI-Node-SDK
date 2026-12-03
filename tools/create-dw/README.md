# create-dw 1.0.0

Scaffold an independent Digital Worker project for `dw-sdk`.

Release tag: `create-dw-v1.0.0`.

```bash
uvx create-dw my-dw
```

The generated project is a normal Python package that depends on the published
`dw-sdk`. It does not copy the SDK source, sample DW or mock services.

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
--sdk-range ">=1.0,<2.0"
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
| `precommit` | `.pre-commit-config.yaml` |
| `vscode` | `.vscode/settings.json`, `extensions.json` |
| `devcontainer` | `.devcontainer/devcontainer.json` |
| `git` | `git init` |
| `install` | `uv lock` / `uv sync` |

## Local SDK development

```bash
create-dw my-dw --sdk-path ../DW-AI-NODE-SDK/ai-node-sdk
```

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
