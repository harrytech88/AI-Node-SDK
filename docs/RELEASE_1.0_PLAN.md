# Release 1.0.0 — Developer Release Plan

**Status:** Released 2026-12-03 (`v1.0.0`, `v1.0.0-rc.1`).<br>
**Kept for:** release rationale, gates and upgrade expectations.

## Goal

Release a stable SDK for teams building Digital Workers, without forcing a
second large migration after they start.

`0.2.0` remains an internal preview. The developer release is `1.0.0` after the
public contract is frozen and two pilot DWs have upgraded successfully.

## Non-goals for 1.0.0

- Real embedding/vector database adapter (deployment-specific).
- Flowable write tools in the debugger (needs RBAC/audit).
- Evaluation judge dashboard.
- Full performance/chaos programme beyond the existing HA smoke.
- SBOM/Trivy as a blocking gate before baseline triage.

## Engineering steps (implement now)

1. **Freeze the public API**
   - Publish `docs/API_STABILITY.md`.
   - Mark stable, beta and internal surfaces.
   - Define semantic-versioning and deprecation rules.

2. **Add package compatibility metadata**
   - `apiVersion` and `requiresSdk` on `DWPackage`.
   - Validate both at package load.
   - Fail fast with an actionable upgrade message.

3. **Add a golden DW compatibility test**
   - Use `sample_dw` as the reference DW.
   - Assert public imports, package metadata and SDK-version compatibility.
   - Run it in CI on every SDK change.

4. **Add developer starter guidance**
   - Minimal DW package template.
   - Testkit usage (`FakeToolInvoker`, `ScriptedLLMProvider`).
   - Local stack and upgrade guidance.

5. **Publish release gates**
   - Update `docs/RELEASE.md` with the 1.0.0 gate list.
   - Document supported upgrade path and rollback.

## Release operation (after engineering steps)

1. Build a `1.0.0-rc.1` package.
2. Two DW teams build or upgrade against the RC.
3. Fix only blockers and developer-experience friction.
4. Release `1.0.0`.
5. Move to `1.0.x` patch-only.

## Definition of done for 1.0.0

- Public API documented and frozen.
- `apiVersion` / `requiresSdk` enforced.
- Golden DW passes on every SDK change.
- Two pilot DWs upgraded.
- CI, HA smoke and golden DW tests green.
- No open P0/P1.
- Remaining P2 items marked Done or Accepted.
- Upgrade and rollback runbooks published.

## Status — 2026-12-03

Engineering steps 1–5 are complete. `1.0.0-rc.1` passed the internal pilot with
`sample_dw` and the minimal `pilot_dw` fixture. `1.0.0` is the first stable
developer release.
