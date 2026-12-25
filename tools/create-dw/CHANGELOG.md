# Changelog

## [2.0.1] — 2026-12-25

### Changed

- Generated projects depend on the `ai-dw-sdk` distribution instead of the
  unavailable `dw-sdk` name.
- Vendored SDK license artifact renamed to `ai-dw-sdk-LICENSE`.

## [2.0.0] — 2026-12-24

### Added

- `--sdk-mode package|local|vendored`; `package` remains the default.
- Vendored SDK mode copies `dw_sdk` and `ai_node_service`, removes the `dw-sdk`
  dependency, and generates provenance, an update script and a local-import test.
- Warning and interactive confirmation when vendored mode is selected.
- Generated resource-checksum pre-commit hook plus
  `scripts/install-git-hooks.sh`; pre-commit framework config includes the
  resource-hash local hook.

### Changed

- Default `--sdk-range` is now `>=2.0,<3.0`, matching `dw-sdk` 2.0.0.
- Generated Docker/Compose image tags use `2.0.0`.
- Generated `dw.yaml` leaves LLM/MCP/memory disabled and unconfigured by default;
  no unused LLM/MCP/Flowable environment references remain in minimal templates.

- `--sdk-path` alone still implies `local` mode for backward compatibility.
- Generated files no longer start with blank lines from template comments.

## [1.0.0] — 2026-12-04

First release of the Digital Worker scaffolding tool.

### Added

- Interactive keyboard wizard with Typer + Questionary + Jinja2.
- `minimal`, `event`, `flowable` and `full` templates.
- Optional Docker, compose, CI, tests, lint, pre-commit, VS Code and devcontainer components.
- Default components: tests, lint, git and install; Docker/CI are opt-in.
- `--sdk-path` local SDK support through `.dw-local-sdk` and `scripts/use-local-sdk.sh`.
- Generated-project tests for all templates and component combinations.
- Runtime image excludes the `create-dw` package and templates.

[1.0.0]: https://github.com/harrytech88/AI-Node-SDK/releases/tag/create-dw-v1.0.0
[2.0.0]: https://github.com/harrytech88/AI-Node-SDK/releases/tag/create-dw-v2.0.0
[2.0.1]: https://github.com/harrytech88/AI-Node-SDK/releases/tag/create-dw-v2.0.1
