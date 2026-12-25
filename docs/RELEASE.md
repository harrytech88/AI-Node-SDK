# Release checklist

See `docs/RELEASE_1.0_PLAN.md` for the developer-release scope and
`docs/API_STABILITY.md` for the compatibility contract.

## 0. Release gates

- `1.0.0` developer-release gate — passed 2026-12-03.
- `2.0.0` major-release gate — passed 2026-12-24 (golden DW and pilot updated to
  the `>=2.0,<3.0` compatibility range).
- `2.0.1` packaging fix — 2026-12-25 (`dw-sdk` distribution renamed to
  `ai-dw-sdk`; `create-dw` regenerated with the new dependency).

This is the reusable gate for future major/minor releases. All runs completed
every item below.

- [x] Public API frozen and documented.
- [x] `api_version` / `requires_sdk` enforced at package load.
- [x] Golden DW compatibility test passes.
- [x] Two pilot DWs built or upgraded against the RC.
- [x] No open P0/P1; remaining P2 items Done or Accepted.
- [x] Upgrade and rollback steps verified.

## 1. Version

- [ ] Update `ai-node-sdk`, `example`, `mockup-services`, `tools/dw-debugger`
      and `tools/create-dw` package versions and `create-dw` latest-tag docs.
- [ ] Update `sample_dw/version.py` and `example/dw.yaml`.
- [ ] Update FastAPI/MCP client version strings and Kubernetes image tags.
- [ ] Run `uv lock`.
- [ ] Regenerate `docs/api/openapi.json` and `docs/api/reference.md`.
- [ ] Update `requires_sdk` defaults/examples and create-dw `--sdk-range`.
- [ ] Add a `CHANGELOG.md` entry (and `tools/create-dw/CHANGELOG.md` if released).

## 2. Quality gates

```bash
uv sync --all-packages --frozen
uv run ruff check ai-node-sdk example mockup-services scripts tools
uv run mypy ai-node-sdk/src --ignore-missing-imports
uv run python scripts/generate_api_reference.py --check
uv run python scripts/export_openapi.py --check
uv run pytest ai-node-sdk/tests example/tests mockup-services/tests tools/dw-debugger/tests
```

Postgres-backed suite:

```bash
POSTGRES_PORT=55432 docker compose -f docker-compose.all.yml up -d postgres
DW_TEST_POSTGRES_DSN=postgresql://dw:dw@127.0.0.1:55432/dw \
  uv run pytest ai-node-sdk/tests example/tests mockup-services/tests tools/dw-debugger/tests
```

## 3. Acceptance

```bash
docker compose -f docker-compose.all.yml -f docker-compose.ha.yml up -d --build
uv run python scripts/ha_smoke.py
uv run python scripts/chaos_all_in_one.py --concurrency 20
uv run python scripts/flowable_demo.py
```

Verify:

- [ ] both API replicas `/readyz` return 200 with `store` and `checkpointer` true;
- [ ] async invocation completes;
- [ ] chat/email scoped resume completes;
- [ ] order support returns DB facts + citations;
- [ ] Flowable suspend/resume reaches `attempt_count=2`;
- [ ] debugger shows graph/node + LLM/MCP child spans;
- [ ] pod kill and PostgreSQL restart recover.

## 4. Supply chain

- [ ] Build release image from `deploy/docker/Dockerfile`.
- [ ] Generate SBOM.
- [ ] Run Trivy image/filesystem scan and triage findings.
- [ ] Confirm base image and Flowable image digests are pinned.
- [ ] Archive SBOM and scan reports with the release.

## 5. Publish

- [ ] Tag `vX.Y.Z` (and `create-dw-vX.Y.Z` for the scaffolding tool).
- [ ] Publish release notes from `CHANGELOG.md` (GitHub Release on the tag).
- [ ] Publish `ai-dw-sdk` to PyPI through `.github/workflows/publish-pypi.yml`.
- [ ] Publish `create-dw` to PyPI through
      `.github/workflows/publish-create-dw-pypi.yml`.
- [ ] Push tagged images to the deployment registry.
- [ ] Update Kubernetes image tags.

### PyPI Trusted Publishing setup

Two workflows use PyPI Trusted Publishing (OIDC) and store no PyPI token in
GitHub:

| PyPI package | Workflow | Release tag | Environment |
|---|---|---|---|
| `ai-dw-sdk` | `.github/workflows/publish-pypi.yml` | `v<version>` | `pypi` |
| `create-dw` | `.github/workflows/publish-create-dw-pypi.yml` | `create-dw-v<version>` | `pypi` |

Each workflow builds and tests its package on a published GitHub Release whose
tag matches the package version, or on manual `workflow_dispatch`. The SDK
workflow ignores `create-dw-v*` releases; the create-dw workflow ignores SDK
releases.

One-time setup on PyPI for each package (use a pending publisher before the
first upload):

- Owner: `harrytech88`
- Repository: `AI-Node-SDK`
- Workflow:
  - `publish-pypi.yml` for `ai-dw-sdk` (`AI-DW-SDK` pending publisher)
  - `publish-create-dw-pypi.yml` for `create-dw`
- Environment: `pypi`

The GitHub repository must have an environment named `pypi`. For release
candidates or dry runs, use a separate package/version and TestPyPI publisher
rather than uploading to the production project names on PyPI.

## 6. Rollback

- Re-deploy the previous image digest.
- Keep the previous PostgreSQL schema version; migrations are additive.
- Do not downgrade a running package if the compatibility fingerprint differs.
- Cancel long-running executions before rolling back a Graph contract change.
