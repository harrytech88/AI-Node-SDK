# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""create-dw command line interface."""

from __future__ import annotations

import sys
from pathlib import Path

import typer

from create_dw.generator import GenerateOptions, ProjectGenerator, generate
from create_dw.validation import (
    COMPONENTS,
    DEFAULT_COMPONENTS,
    README_LANGUAGES,
    TEMPLATES,
    derive_dw_id,
    derive_package_name,
    parse_components,
    validate_dw_id,
    validate_package_name,
    validate_project_name,
)

app = typer.Typer(
    add_completion=False,
    no_args_is_help=False,
    help="Scaffold an independent Digital Worker project.",
)

_DEFAULT_COMPONENT_CHOICES = [
    ("Unit tests", "tests"),
    ("Ruff + mypy", "lint"),
    ("Git init", "git"),
    ("Install dependencies", "install"),
    ("Dockerfile", "docker"),
    ("Local dev compose", "compose"),
    ("GitHub Actions CI", "ci"),
    ("Pre-commit", "precommit"),
    ("VS Code settings", "vscode"),
    ("Devcontainer", "devcontainer"),
]


def _interactive() -> bool:
    return sys.stdin.isatty()


def _prompt_components() -> frozenset[str]:
    import questionary

    selected = questionary.checkbox(
        "Select components (Space to toggle, Enter to confirm)",
        choices=[
            questionary.Choice(label, value=value, checked=value in DEFAULT_COMPONENTS)
            for label, value in _DEFAULT_COMPONENT_CHOICES
        ],
    ).ask()
    return frozenset(selected or [])


def _prompt_template() -> str:
    import questionary

    selected = questionary.select(
        "Template",
        choices=[
            questionary.Choice("Minimal", value="minimal"),
            questionary.Choice("Event / HITL", value="event"),
            questionary.Choice("Flowable", value="flowable"),
            questionary.Choice("Full (event + Flowable + LLM + MCP + artifact)", value="full"),
        ],
    ).ask()
    return selected or "minimal"


def _prompt_readme_language() -> str:
    import questionary

    selected = questionary.select(
        "Generated README language",
        choices=[
            questionary.Choice("English", value="en"),
            questionary.Choice("Tiếng Việt", value="vi"),
            questionary.Choice("Bilingual", value="bilingual"),
        ],
    ).ask()
    return selected or "en"


def _prompt_sdk_path(default_range: str) -> tuple[str, Path | None]:
    import questionary

    source = questionary.select(
        "SDK source",
        choices=[
            questionary.Choice("Published package", value="published"),
            questionary.Choice("Local SDK path", value="local"),
        ],
    ).ask()
    if source == "local":
        path = questionary.path("Path to ai-node-sdk").ask()
        if not path:
            raise typer.BadParameter("local SDK path is required")
        return default_range, Path(path).expanduser()
    return default_range, None


@app.command()
def create(
    target: str | None = typer.Argument(
        default=None, help="Target project directory"
    ),
    template: str | None = typer.Option(
        None, help=f"Template: {', '.join(TEMPLATES)}"
    ),
    components: str | None = typer.Option(
        None, help=f"Comma-separated components: {', '.join(COMPONENTS)}"
    ),
    package_name: str | None = typer.Option(None, help="Python package name"),
    dw_id: str | None = typer.Option(None, help="DW package id"),
    sdk_range: str = typer.Option(">=1.0,<2.0", help="dw-sdk version range"),
    sdk_path: Path | None = typer.Option(
        None, help="Local ai-node-sdk path (development only)"
    ),
    readme_language: str | None = typer.Option(
        None, help=f"README language: {', '.join(README_LANGUAGES)}"
    ),
    force: bool = typer.Option(False, "--force", help="Overwrite non-empty target"),
    no_input: bool = typer.Option(False, "--no-input", help="Never prompt"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Use defaults without confirmation"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Print files without writing"),
    no_install: bool = typer.Option(False, "--no-install", help="Skip uv lock/sync"),
    no_git: bool = typer.Option(False, "--no-git", help="Skip git init"),
) -> None:
    """Create a Digital Worker project."""

    interactive = _interactive() and not no_input and not yes
    try:
        if target:
            target_path = Path(target).expanduser()
            project_name = target_path.resolve().name
            validate_project_name(project_name)
        elif interactive:
            import questionary

            target = questionary.text("Project directory", default="my-dw").ask()
            if not target:
                raise typer.BadParameter("project directory is required")
            target_path = Path(target).expanduser()
            project_name = target_path.resolve().name
            validate_project_name(project_name)
        else:
            raise typer.BadParameter("project directory is required")

        if template is None:
            template = _prompt_template() if interactive else "minimal"
        if template not in TEMPLATES:
            raise typer.BadParameter(
                f"unknown template {template!r}; valid: {', '.join(TEMPLATES)}"
            )

        if components is not None:
            selected_components = parse_components(components)
        elif interactive:
            selected_components = _prompt_components()
        else:
            selected_components = frozenset(DEFAULT_COMPONENTS)
        if no_install:
            selected_components = selected_components - {"install"}
        if no_git:
            selected_components = selected_components - {"git"}

        default_package = derive_package_name(project_name)
        if package_name is None:
            if interactive:
                import questionary

                package_name = questionary.text(
                    "Python package name", default=default_package
                ).ask()
            else:
                package_name = default_package
        package_name = validate_package_name(package_name or default_package)

        if dw_id is None:
            dw_id = derive_dw_id(project_name)
            if interactive:
                import questionary

                dw_id = questionary.text("DW package id", default=dw_id).ask()
        dw_id = validate_dw_id(dw_id or derive_dw_id(project_name))

        if sdk_path is None and interactive:
            sdk_range, sdk_path = _prompt_sdk_path(sdk_range)

        if readme_language is None:
            readme_language = _prompt_readme_language() if interactive else "en"
        if readme_language not in README_LANGUAGES:
            raise typer.BadParameter(
                f"readme language must be one of: {', '.join(README_LANGUAGES)}"
            )

        options = GenerateOptions(
            target=target_path,
            project_name=project_name,
            package_name=package_name,
            dw_id=dw_id,
            template=template,
            components=selected_components,
            sdk_range=sdk_range,
            readme_language=readme_language,
            sdk_path=sdk_path,
            force=force,
            dry_run=dry_run,
            install="install" in selected_components,
            git="git" in selected_components,
        )
        generator = ProjectGenerator(options)
        if dry_run:
            files_map = generator.render_files()
            typer.echo(generator.tree([target_path / path for path in files_map]))
            return

        if interactive:
            import questionary

            summary = (
                f"Create {target_path}?\n"
                f"  template: {template}\n"
                f"  package: {package_name}\n"
                f"  components: {', '.join(sorted(selected_components)) or 'none'}\n"
                f"  SDK range: {sdk_range}\n"
                f"  README: {readme_language}"
            )
            if not questionary.confirm(summary, default=True).ask():
                typer.echo("Cancelled.")
                raise typer.Exit(code=1)

        paths, messages = generate(options)
        typer.echo(generator.tree(paths))
        for message in messages:
            typer.echo(f"✓ {message}")
        if sdk_path is not None:
            typer.echo(
                "Local SDK configured. Run: bash scripts/use-local-sdk.sh"
            )
    except typer.BadParameter:
        raise
    except (ValueError, FileExistsError, RuntimeError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc


def main() -> None:
    app()


if __name__ == "__main__":
    main()
