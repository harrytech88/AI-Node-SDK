# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from dw_sdk import (
    DWPackage,
    GraphSpec,
    PackageResourceResolver,
    SkillCatalog,
    load_agents_md,
    load_skills,
)
from dw_sdk.testing import NodeTestHarness


def write_skill(root: Path, folder: str, frontmatter: str, body: str) -> Path:
    skill_dir = root / folder
    skill_dir.mkdir(parents=True, exist_ok=True)
    path = skill_dir / "SKILL.md"
    path.write_text(f"---\n{frontmatter}---\n\n{body}\n", encoding="utf-8")
    return skill_dir


def write_resources(root: Path) -> PackageResourceResolver:
    capability = root / "resources" / "demo"
    capability.mkdir(parents=True)
    (capability / "manifest.yaml").write_text(
        "apiVersion: dw-sdk/v1\n"
        "kind: Capability\n"
        "metadata:\n"
        "  id: demo\n"
        "resources: {}\n",
        encoding="utf-8",
    )
    resolver = PackageResourceResolver(root / "resources")
    resolver.load_all()
    return resolver


def test_load_skills_discovers_frontmatter_files_and_metadata(tmp_path: Path) -> None:
    refund = write_skill(
        tmp_path,
        "skills/refund-policy",
        "name: refund-policy\n"
        "description: Decide refund eligibility.\n"
        "allowed-tools:\n"
        "  - orders.get\n"
        "  - refund.create\n"
        "version: '1.2'\n",
        "# Refund policy\n\nCheck the delivery date and policy.",
    )
    (refund / "references").mkdir()
    (refund / "references" / "rules.md").write_text("30 days", encoding="utf-8")
    write_skill(
        tmp_path,
        ".agents/skills/status",
        "description: Answer order status questions.\n",
        "Use the order lookup tool.",
    )

    catalog = load_skills(tmp_path)
    assert catalog.names() == ["refund-policy", "status"]
    refund_skill = catalog.require("refund-policy")
    assert refund_skill.description == "Decide refund eligibility."
    assert refund_skill.allowed_tools == ("orders.get", "refund.create")
    assert refund_skill.metadata["version"] == "1.2"
    assert refund_skill.files == ("SKILL.md", "references/rules.md")
    assert refund_skill.checksum
    assert "Check the delivery date" in refund_skill.render()
    assert "Use the order lookup tool" in catalog.require("status").instructions
    assert catalog.render(["refund-policy"]).startswith("# Skill: refund-policy")
    assert catalog.select(["status"]).names() == ["status"]
    assert catalog.fingerprint()


def test_load_skills_can_use_explicit_directory_and_detect_errors(tmp_path: Path) -> None:
    write_skill(tmp_path, "custom/a", "name: a\n", "A")
    catalog = load_skills(tmp_path, directories=["custom"])
    assert catalog.names() == ["a"]

    with pytest.raises(FileNotFoundError):
        load_skills(tmp_path / "missing")
    with pytest.raises(FileNotFoundError):
        load_skills(tmp_path, directories=["empty"], missing_ok=False)

    write_skill(tmp_path, "skills/one", "name: duplicate\n", "one")
    write_skill(tmp_path, "skills/two", "name: duplicate\n", "two")
    with pytest.raises(ValueError, match="duplicate skill"):
        load_skills(tmp_path)

    bad = tmp_path / "skills" / "broken"
    bad.mkdir(parents=True)
    (bad / "SKILL.md").write_text("---\nname: [broken\n---\nbody\n", encoding="utf-8")
    with pytest.raises(ValueError, match="frontmatter"):
        load_skills(tmp_path, directories=["skills/broken"])


def test_load_agents_md_is_hierarchical_and_renders_scopes(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text("# Root rules\n\nKeep secrets out of logs.", encoding="utf-8")
    node_dir = tmp_path / "nodes" / "support"
    node_dir.mkdir(parents=True)
    (node_dir / "AGENTS.md").write_text(
        "# Support rules\n\nUse the approved refund tool.", encoding="utf-8"
    )
    (tmp_path / "nodes" / "AGENTS.md").write_text(
        "# Nodes rules\n\nValidate inputs.", encoding="utf-8"
    )
    (node_dir / "agent.py").write_text("", encoding="utf-8")

    instructions = load_agents_md(tmp_path, target=node_dir / "agent.py")
    assert [doc.scope for doc in instructions.documents] == [".", "nodes", "nodes/support"]
    rendered = instructions.render()
    assert "# AGENTS.md (.)" in rendered
    assert "# AGENTS.md (nodes/support)" in rendered
    assert rendered.index("Root rules") < rendered.index("Nodes rules") < rendered.index(
        "Support rules"
    )
    assert instructions.fingerprint()

    with pytest.raises(ValueError):
        load_agents_md(tmp_path, target=tmp_path.parent / "outside")
    outside = tmp_path.parent / "outside-agents"
    outside.mkdir(exist_ok=True)
    with pytest.raises(ValueError):
        load_agents_md(tmp_path, target=outside)
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(FileNotFoundError):
        load_agents_md(empty, missing_ok=False)


def test_node_context_exposes_skills_and_agents_md(tmp_path: Path) -> None:
    write_skill(
        tmp_path,
        "skills/refund",
        "name: refund\nallowed-tools: refund.create\n",
        "Refund instructions.",
    )
    (tmp_path / "AGENTS.md").write_text("Root instructions.", encoding="utf-8")
    package = DWPackage(
        package_id="skill-demo",
        version="0.1.0",
        graphs={
            "noop": GraphSpec(
                graph_id="noop",
                builder=lambda services, checkpointer: None,
            )
        },
        resources=write_resources(tmp_path),
        skills=load_skills(tmp_path),
        agents_md=load_agents_md(tmp_path),
    )
    package.validate()

    with NodeTestHarness(package=package) as harness:
        context = harness.make_scope().context_for("agent")
        assert context.skills.require("refund").allowed_tools == ("refund.create",)
        assert "Root instructions" in context.agents_md.render()
        rendered = context.agent_instructions(skills=["refund"])
        assert "# AGENTS.md (.)" in rendered
        assert "# Skill: refund" in rendered
        assert "Refund instructions." in rendered
        with pytest.raises(KeyError):
            context.agent_instructions(skills=["missing"])

    baseline = package.compute_compatibility_id()
    write_skill(
        tmp_path,
        "skills/refund",
        "name: refund\n",
        "Changed refund instructions.",
    )
    package.skills = SkillCatalog([load_skills(tmp_path).require("refund")])
    assert package.compute_compatibility_id() != baseline


def test_skills_load_from_resources_with_legacy_fallback(tmp_path: Path) -> None:
    skill_dir = write_skill(
        tmp_path,
        "resources/demo/skills/refund",
        "name: refund\ndescription: Manifest-declared skill.\n",
        "Resource skill instructions.",
    )
    digest = hashlib.sha256((skill_dir / "SKILL.md").read_bytes()).hexdigest()
    capability = tmp_path / "resources" / "demo"
    (capability / "manifest.yaml").write_text(
        "apiVersion: dw-sdk/v1\n"
        "kind: Capability\n"
        "metadata:\n"
        "  id: demo\n"
        "resources:\n"
        "  skills/refund:\n"
        "    path: skills/refund/SKILL.md\n"
        '    version: "1.0"\n'
        f"    sha256: {digest}\n"
        "    media_type: text/markdown\n",
        encoding="utf-8",
    )
    resolver = PackageResourceResolver(tmp_path / "resources")
    resolver.load_all()
    resource_skill = resolver.get_skill("demo", "skills/refund", "1.0")
    assert resource_skill.instructions == "Resource skill instructions."
    assert [skill.name for skill in resolver.list_skills("demo")] == ["refund"]

    write_skill(tmp_path, "skills/legacy", "name: legacy\n", "Legacy skill.")
    catalog = load_skills(tmp_path)
    assert catalog.names() == ["legacy", "refund"]
    assert catalog.require("refund").instructions == "Resource skill instructions."

    write_skill(tmp_path, "skills/refund", "name: refund\n", "Legacy duplicate.")
    catalog = load_skills(tmp_path)
    assert catalog.require("refund").instructions == "Resource skill instructions."
