# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Command-line entry points for the AI Node Service."""

from __future__ import annotations

import asyncio
import importlib
import json
from pathlib import Path

import typer
from dw_sdk.artifacts.store import create_artifact_store
from dw_sdk.config.schemas import ConfigError
from dw_sdk.errors.base import safe_error_info
from dw_sdk.evaluation.regression import compare_reports, load_report
from dw_sdk.evaluation.runner import load_dataset, run_graph_cases, run_node_case
from dw_sdk.execution.memory import MemoryExecutionStore
from dw_sdk.execution.scope import GraphServices
from dw_sdk.llm.service import LLMService, OpenAIProvider
from dw_sdk.mcp.client import MCPToolClient
from dw_sdk.observability.telemetry import Telemetry, configure_logging

from ai_node_service.app import create_app
from ai_node_service.package import load_package
from ai_node_service.resources import check_resource_manifests
from ai_node_service.settings import AppSettings, load_app_settings

app = typer.Typer(help="Digital Worker AI Node Service", no_args_is_help=True)
resources_app = typer.Typer(
    help="Resource manifest checksum tools.",
    no_args_is_help=True,
)
app.add_typer(resources_app, name="resources")


@resources_app.command("check")
def resources_check(
    paths: list[Path] = typer.Option(
        [],
        "--path",
        "-p",
        help="Manifest file or directory; defaults to current directory",
    ),
) -> None:
    """Check resource manifest sha256 values without modifying files."""

    try:
        changes, manifests = check_resource_manifests(paths)
    except (OSError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    if not manifests:
        typer.echo("No capability manifest.yaml files found.", err=True)
        raise typer.Exit(code=1)
    if changes:
        for change in changes:
            typer.echo(
                f"MISMATCH {change.manifest}: {change.resource_id} "
                f"({change.path}) expected={change.new_sha256}"
            )
        typer.echo(
            "WARNING: resource manifest checksum is stale. "
            "Run: ai-node-service resources sync --path <resources-dir>",
            err=True,
        )
        raise typer.Exit(code=1)
    typer.echo(f"Resource manifests up to date ({len(manifests)} checked).")


@resources_app.command("sync")
def resources_sync(
    paths: list[Path] = typer.Option(
        [],
        "--path",
        "-p",
        help="Manifest file or directory; defaults to current directory",
    ),
) -> None:
    """Rewrite stale resource manifest sha256 values in place."""

    try:
        changes, manifests = check_resource_manifests(paths, write=True)
    except (OSError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    if not manifests:
        typer.echo("No capability manifest.yaml files found.", err=True)
        raise typer.Exit(code=1)
    for change in changes:
        typer.echo(
            f"Updated {change.manifest}: {change.resource_id} "
            f"({change.path}) -> {change.new_sha256}"
        )
    if changes:
        typer.echo(
            f"Synced {len(changes)} resource hash(es). "
            "Remember to bump resource version when content changes."
        )
    else:
        typer.echo(f"Resource manifests already up to date ({len(manifests)} checked).")


def _settings(config: list[str], overrides: dict | None = None) -> AppSettings:
    return load_app_settings(config or None, overrides=overrides)


@app.command()
def version() -> None:
    """Print the SDK/service version."""

    import dw_sdk

    typer.echo(dw_sdk.__version__)


@app.command()
def check_config(
    config: list[str] = typer.Option([], "--config", "-c", help="Config YAML file(s)"),
) -> None:
    """Validate configuration and print a secret-safe snapshot."""

    try:
        settings = _settings(config)
    except ConfigError as exc:
        typer.echo(f"invalid configuration: {exc}", err=True)
        raise typer.Exit(code=2) from exc
    typer.echo(json.dumps(settings.model_dump(mode="json"), indent=2))


@app.command()
def serve(
    package: str | None = typer.Option(None, help="DW package target module:factory"),
    config: list[str] = typer.Option([], "--config", "-c", help="Config YAML file(s)"),
    host: str | None = typer.Option(None),
    port: int | None = typer.Option(None),
    workers: bool = typer.Option(True, help="Start recovery/Flowable workers"),
) -> None:
    """Run the AI Node Service HTTP application."""

    import uvicorn

    overrides: dict = {}
    if host is not None or port is not None or package is not None:
        overrides["service"] = {}
        if host is not None:
            overrides["service"]["host"] = host
        if port is not None:
            overrides["service"]["port"] = port
        if package is not None:
            overrides["service"]["package"] = package
    try:
        settings = _settings(config, overrides)
    except ConfigError as exc:
        typer.echo(f"invalid configuration: {exc}", err=True)
        raise typer.Exit(code=2) from exc
    application = create_app(settings=settings, start_workers=workers)
    uvicorn.run(
        application,
        host=settings.service.host,
        port=settings.service.port,
        log_config=None,
        access_log=False,
    )


@app.command("flowable-worker")
def flowable_worker(
    package: str | None = typer.Option(None, help="DW package target module:factory"),
    config: list[str] = typer.Option([], "--config", "-c", help="Config YAML file(s)"),
) -> None:
    """Run only the service lifecycle and Flowable External Worker."""

    import asyncio
    import signal

    from ai_node_service.runtime.service import ServiceRuntime

    overrides: dict[str, object] = {"flowable": {"enabled": True}}
    if package:
        overrides["service"] = {"package": package}
    try:
        settings = _settings(config, overrides)
    except ConfigError as exc:
        typer.echo(f"invalid configuration: {exc}", err=True)
        raise typer.Exit(code=2) from exc
    runtime = ServiceRuntime(settings, start_workers=True)

    async def _run() -> None:
        await runtime.start()
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, stop.set)
            except NotImplementedError:  # pragma: no cover - Windows
                pass
        try:
            await stop.wait()
        finally:
            await runtime.stop()

    asyncio.run(_run())


@app.command("eval")
def eval_command(
    dataset: Path = typer.Option(..., exists=True, dir_okay=False, help="JSONL dataset"),
    graph: str = typer.Option(..., help="graph_id to evaluate"),
    package: str | None = typer.Option(None, help="DW package target module:factory"),
    config: list[str] = typer.Option([], "--config", "-c", help="Config YAML file(s)"),
) -> None:
    """Run an offline golden-dataset evaluation for one Graph."""

    async def _run() -> None:
        settings = _settings(config)
        pkg = load_package(package or settings.service.package)
        spec = pkg.graphs.get(graph)
        if spec is None:
            typer.echo(f"unknown graph: {graph}", err=True)
            raise typer.Exit(code=2)
        configure_logging(settings.log_level, json_logs=settings.service.json_logs)
        telemetry = Telemetry(service_name="dw-eval", enabled=False)
        store = MemoryExecutionStore()
        await store.initialize()
        llm = LLMService(OpenAIProvider(settings.llm), settings.llm, telemetry=telemetry)
        tools = MCPToolClient(settings.mcp, telemetry=telemetry)
        services = GraphServices(
            llm=llm,
            tools=tools,
            artifacts=create_artifact_store(settings.artifacts),
            resources=pkg.resources,
            telemetry=telemetry,
            config=settings.model_dump(mode="json"),
            skills=pkg.skills,
            agents_md=pkg.agents_md,
        )
        from langgraph.checkpoint.memory import InMemorySaver

        compiled = spec.builder(services, InMemorySaver())
        cases = load_dataset(dataset)

        def config_factory(case, thread_id):
            from dw_sdk.contracts.envelopes import ExecutionMetadata
            from dw_sdk.execution.scope import AttemptScope
            from dw_sdk.runtime.concurrency import CancellationHandle, Deadline

            scope = AttemptScope(
                execution=ExecutionMetadata(
                    package_id=pkg.package_id,
                    package_version=pkg.version,
                    graph_id=graph,
                    execution_id=thread_id,
                    attempt_id="eval-attempt",
                ),
                services=services,
                deadline=Deadline.after(settings.runtime.attempt_deadline_seconds),
                cancellation=CancellationHandle(),
            )
            return {"configurable": {"thread_id": thread_id, "dw_scope": scope}}

        report = await run_graph_cases(
            compiled,
            cases,
            output_model=spec.output_model,
            config_factory=config_factory,
        )
        typer.echo(json.dumps(report.model_dump(mode="json"), indent=2))
        await tools.close()
        await llm.close()

    try:
        asyncio.run(_run())
    except Exception as exc:
        info = safe_error_info(exc)
        typer.echo(json.dumps(info.model_dump(mode="json"), indent=2), err=True)
        raise typer.Exit(code=1) from exc


@app.command("eval-node")
def eval_node_command(
    node_target: str = typer.Option(..., help="Node class target module:Class"),
    dataset: Path = typer.Option(..., exists=True, dir_okay=False, help="JSONL dataset"),
    package: str | None = typer.Option(None, help="DW package target module:factory"),
    config: list[str] = typer.Option([], "--config", "-c", help="Config YAML file(s)"),
) -> None:
    """Run an offline golden-dataset evaluation for one Node."""

    async def _run() -> None:
        from dw_sdk.contracts.envelopes import ExecutionMetadata

        settings = _settings(config)
        pkg = load_package(package or settings.service.package)
        configure_logging(settings.log_level, json_logs=settings.service.json_logs)
        telemetry = Telemetry(service_name="dw-eval-node", enabled=False)
        llm = LLMService(OpenAIProvider(settings.llm), settings.llm, telemetry=telemetry)
        tools = MCPToolClient(settings.mcp, telemetry=telemetry)
        artifacts = create_artifact_store(settings.artifacts)
        module_name, separator, attribute = node_target.partition(":")
        if not separator:
            typer.echo("node target must be module:Class", err=True)
            raise typer.Exit(code=2)
        module = importlib.import_module(module_name)
        factory = getattr(module, attribute)
        node = factory() if isinstance(factory, type) else factory
        results = []
        for case in load_dataset(dataset):
            result = await run_node_case(
                node,
                case,
                execution=ExecutionMetadata(
                    package_id=pkg.package_id,
                    package_version=pkg.version,
                    graph_id="node-eval",
                    execution_id=f"eval-node-{case.id}",
                    attempt_id="eval-node-attempt",
                ),
                llm=llm,
                tools=tools,
                artifacts=artifacts,
                resources=pkg.resources,
                config=settings.model_dump(mode="json"),
                telemetry=telemetry,
                skills=pkg.skills,
                agents_md=pkg.agents_md,
            )
            results.append(result)
        passed = sum(1 for item in results if item.passed)
        report = {
            "node": node_target,
            "total": len(results),
            "passed": passed,
            "failed": len(results) - passed,
            "results": [item.model_dump(mode="json") for item in results],
        }
        typer.echo(json.dumps(report, indent=2))
        await tools.close()
        await llm.close()

    try:
        asyncio.run(_run())
    except Exception as exc:
        info = safe_error_info(exc)
        typer.echo(json.dumps(info.model_dump(mode="json"), indent=2), err=True)
        raise typer.Exit(code=1) from exc


@app.command("eval-compare")
def eval_compare_command(
    baseline: Path = typer.Option(..., exists=True, dir_okay=False, help="Baseline report JSON"),
    candidate: Path = typer.Option(..., exists=True, dir_okay=False, help="Candidate report JSON"),
    max_regressions: int = typer.Option(0, min=0, help="Allowed number of regressed cases"),
    output: Path | None = typer.Option(None, help="Optional comparison JSON output path"),
) -> None:
    """Compare two offline evaluation reports and fail on regressions."""

    comparison = compare_reports(
        load_report(baseline), load_report(candidate), max_regressions=max_regressions
    )
    rendered = comparison.to_json()
    if output is not None:
        output.write_text(rendered, encoding="utf-8")
    typer.echo(rendered)
    if not comparison.passed:
        raise typer.Exit(code=1)


if __name__ == "__main__":
    app()
