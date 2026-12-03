from __future__ import annotations

from pathlib import Path

import pytest
from dw_sdk.errors.base import TechnicalError
from dw_sdk.resources.manifest import PackageResourceResolver, ResourceKind

EXAMPLE_RESOURCES = Path(__file__).parents[2] / "example" / "sample_dw" / "resources"


@pytest.fixture
def resolver() -> PackageResourceResolver:
    resolver = PackageResourceResolver(EXAMPLE_RESOURCES)
    resolver.load_all()
    return resolver


def test_all_mvp_resource_types_load(resolver):
    assert resolver.get_text("document-review", "instruction", "1.2").startswith("# Document review")
    assert "Digital Worker" in resolver.get_text("document-review", "prompts/system", "2.0")
    assert "Document review report" in resolver.get_text(
        "document-review", "templates/report", "1.0"
    )
    schema = resolver.get_json("document-review", "schemas/output", "1.0")
    assert schema["type"] == "object"
    assert resolver.get_json("document-review", "samples/analysis", "1.0")["risk_score"] == 12
    resource = resolver.get("document-review", "prompts/system", "2.0")
    assert resource.kind == ResourceKind.PROMPT
    assert resource.version == "2.0"


def test_missing_resource_and_version_fail_explicitly(resolver):
    with pytest.raises(TechnicalError) as missing:
        resolver.get_text("document-review", "prompts/missing")
    assert missing.value.code == "RESOURCE_ERROR"
    with pytest.raises(TechnicalError):
        resolver.get_text("document-review", "instruction", "9.9")
    with pytest.raises(TechnicalError):
        resolver.get_text("other-package", "instruction")


def test_runtime_override_has_precedence_and_keeps_contract(resolver):
    overridden = resolver.with_overrides(
        {"document-review/prompts/system": "OVERRIDDEN PROMPT"}
    )
    assert overridden.get_text("document-review", "prompts/system") == "OVERRIDDEN PROMPT"
    # Base resolver remains unchanged.
    assert "Digital Worker" in resolver.get_text("document-review", "prompts/system")


def test_override_must_target_declared_resource(resolver):
    with pytest.raises(TechnicalError):
        resolver.with_overrides({"document-review/prompts/unknown": "x"})
    with pytest.raises(TechnicalError):
        resolver.with_overrides({"unknown/instruction": "x"})


def test_capability_isolation(resolver):
    assert resolver.capability_ids() == [
        "document-review",
        "email-followup",
        "employee-followup",
        "order-support",
        "product-advisor",
    ]
    with pytest.raises(TechnicalError):
        resolver.get_text("employee-followup", "instructions/not-there")


def test_manifest_path_traversal_rejected(tmp_path):
    capability = tmp_path / "resources" / "bad"
    (capability / "instructions").mkdir(parents=True)
    (tmp_path / "outside.md").write_text("secret", encoding="utf-8")
    (capability / "manifest.yaml").write_text(
        """
apiVersion: dw-sdk/v1
kind: Capability
metadata: {id: bad}
resources:
  instruction: {path: ../../outside.md, version: "1.0"}
""",
        encoding="utf-8",
    )
    resolver = PackageResourceResolver(tmp_path / "resources")
    with pytest.raises(TechnicalError):
        resolver.load_all()


def test_invalid_manifest_kind_rejected(tmp_path):
    capability = tmp_path / "resources" / "bad"
    capability.mkdir(parents=True)
    (capability / "manifest.yaml").write_text(
        """
apiVersion: dw-sdk/v1
kind: NotCapability
metadata: {id: bad}
resources: {}
""",
        encoding="utf-8",
    )
    with pytest.raises(TechnicalError):
        PackageResourceResolver(tmp_path / "resources").load_all()


def test_resource_fingerprint_tracks_content_and_overrides(resolver):
    baseline = resolver.fingerprint()
    same = PackageResourceResolver(EXAMPLE_RESOURCES)
    same.load_all()
    assert same.fingerprint() == baseline

    overridden = resolver.with_overrides(
        {"document-review/prompts/system": "Different prompt content"}
    )
    assert overridden.fingerprint() != baseline


def test_package_compatibility_changes_with_resources(sample_package):
    baseline = sample_package.compute_compatibility_id()
    overridden = sample_package.resources.with_overrides(
        {"document-review/prompts/system": "Different prompt content"}
    )
    sample_package.resources = overridden
    assert sample_package.compute_compatibility_id() != baseline
