# Skills and AGENTS.md

The SDK supports package-local **skills** and hierarchical **AGENTS.md**
instructions for AI Nodes and agent loops.

This is a package-local convention, not a central registry or remote skill
marketplace. Files travel with the DW package, just like resources.

## 1. Directory conventions

### Skills

Skills are **capability resources**. Preferred layout is manifest-declared
`skills/...` resources under `resources/`:

```text
<package>/
└── resources/
    └── <capability>/
        ├── manifest.yaml
        └── skills/
            └── <skill-name>/
                ├── SKILL.md
                ├── references/
                └── scripts/
```

Manifest entry:

```yaml
resources:
  skills/<skill-name>:
    path: skills/<skill-name>/SKILL.md
    version: "1.0"
    sha256: "<sha256 của SKILL.md>"
    media_type: text/markdown
```

`PackageResourceResolver.get_skill(capability, "skills/<skill-name>", version)`
and `list_skills()` load these as `SkillSpec`; the whole skill directory is
included in `files`/checksum.

After editing a manifest-declared skill, update the `SKILL.md` checksum in the
manifest:

```bash
uv run ai-node-service resources check --path path/to/resources
uv run ai-node-service resources sync --path path/to/resources
```

Bump the resource `version` when skill content changes. `check` fails on
mismatch; `sync` rewrites only stale `sha256` values. `AGENTS.md` and legacy
filesystem skills are not in `manifest.yaml`, so they need no manifest update.

Legacy filesystem locations remain supported as fallback:

```text
<package>/
├── skills/<skill-name>/SKILL.md
└── .agents/skills/<skill-name>/SKILL.md
```

If the same skill name exists both in resources and legacy directories, the
manifest-declared resource wins. Use `directories=[...]` to explicitly scan
another location (for example `.opencode/skills`).

### AGENTS.md

```text
<package>/
├── AGENTS.md                 # package-wide
├── nodes/
│   ├── AGENTS.md             # applies under nodes/
│   └── support/
│       └── AGENTS.md         # applies under nodes/support/
└── graphs/
```

`load_agents_md(root, target=...)` loads only `AGENTS.md` files on the path from
root to that target, broadest first.

## 2. SKILL.md format

`SKILL.md` uses optional YAML frontmatter followed by Markdown instructions:

```markdown
---
name: refund-policy
description: Decide refund eligibility using delivery date and policy.
allowed-tools:
  - orders.get
  - refund.create
version: "1.2"
---

# Refund policy

1. Read the delivery date.
2. Check the return window in the policy resource.
3. Use `refund.create` only after eligibility is confirmed.
```

Supported frontmatter:

| Field | Meaning |
|---|---|
| `name` | Skill name; defaults to the skill directory name |
| `description` | Short description for selection/routing |
| `allowed-tools` / `allowed_tools` | List or comma/space-separated tool names |
| Other keys | Preserved in `SkillSpec.metadata` |

- The `SKILL.md` body becomes `SkillSpec.instructions`.
- `SkillSpec.files` lists all files in the skill directory, including
  `references/` and `scripts/`.
- `SkillSpec.checksum` hashes all files in the skill directory.
- Names must be unique within a package and contain letters, digits, `.`, `_` or
  `-`.
- `allowed-tools` is descriptive metadata for your policy/prompt selection. The
  SDK does **not** automatically authorise tools from a skill; tool execution
  still requires `ToolSpec`/`ToolCatalog`, `call_tool()` and MCP allowlists.

## 3. Loading skills

```python
from dw_sdk import load_skills

skills = load_skills(package_root)
print(skills.names())                    # ["refund-policy", ...]
skill = skills.require("refund-policy")
print(skill.description)
print(skill.instructions)
print(skill.allowed_tools)
print(skill.files)
```

`load_skills(package_root)` first loads manifest-declared `skills/...`
resources from `package_root/resources`. If none are found, it falls back to
legacy `skills/` and `.agents/skills/`. Explicit directory:

```python
skills = load_skills(package_root, directories=[".opencode/skills"])
```

`load_skills()` fails on:

- missing root;
- malformed or unterminated YAML frontmatter;
- duplicate skill names;
- invalid skill names;
- missing skills when `missing_ok=False`.

An empty result is allowed by default (`missing_ok=True`).

`SkillCatalog` methods:

```python
skills.names()                 # sorted skill names
skills.all()                   # sorted SkillSpec objects
skills.get("refund-policy")    # SkillSpec | None
skills.require("refund-policy")# SkillSpec or KeyError
skills.select(["refund-policy"])
skills.render()                # all skills as prompt text
skills.render(["refund-policy"])
skills.fingerprint()           # deterministic content fingerprint
```

## 4. Loading AGENTS.md

```python
from pathlib import Path

from dw_sdk import load_agents_md

agents = load_agents_md(package_root)
print(agents.render())
```

Hierarchical example:

```python
agents = load_agents_md(
    package_root,
    target=Path(__file__),  # file or directory inside package_root
)
```

Result `agents.documents` is ordered root → more specific:

```text
.
nodes
nodes/support
```

`AgentsDocument` fields:

- `path` — resolved `AGENTS.md` path;
- `scope` — relative directory (`.`, `nodes`, `nodes/support`);
- `content` — Markdown content;
- `checksum` — content checksum.

`AgentsInstructions.render()` emits each document with a scope heading:

```markdown
# AGENTS.md (.)

...

# AGENTS.md (nodes/support)

...
```

Other methods:

```python
bool(agents)                   # whether any AGENTS.md was loaded
len(agents)
agents.documents
agents.render()
agents.fingerprint()
```

`target` must remain inside `root`. Sibling directories outside the root-to-target
path are not loaded. By default no `AGENTS.md` is not an error; pass
`missing_ok=False` to require at least one file.

## 5. Package integration

Register skills and AGENTS.md on `DWPackage` so every Node gets them through
`NodeContext`:

```python
from pathlib import Path

from dw_sdk import DWPackage, load_agents_md, load_skills


def create_package() -> DWPackage:
    root = Path(__file__).parent
    return DWPackage(
        package_id="my-dw",
        version="1.0.0",
        graphs={...},
        resources=resolver,
        skills=load_skills(root),
        agents_md=load_agents_md(root),
    )
```

`load_skills(root)` auto-discovers manifest-declared skills under
`resources/` first, then falls back to legacy `skills/`/`.agents/skills/`.
`DWPackage.compute_compatibility_id()` includes skill and AGENTS.md fingerprints,
so changing instructions changes the compatibility fingerprint.

The service and `NodeTestHarness(package=package)` pass:
- `context.skills`
- `context.agents_md`

into every `NodeContext`.

## 6. Using instructions in a Node

```python
from dw_sdk import BaseNode, NodeContext


class SupportNode(BaseNode[SupportInput, SupportOutput]):
    async def execute(self, input: SupportInput, context: NodeContext) -> SupportOutput:
        context.check_active()

        system = context.agent_instructions(
            skills=["refund-policy"],
        )

        response = await context.llm.generate(
            [
                {"role": "system", "content": system},
                {"role": "user", "content": input.question},
            ],
            timeout=context.deadline.remaining(),
        )
        return SupportOutput(answer=response.text)
```

`context.agent_instructions(skills=[...])` renders:

1. `AGENTS.md` instructions (root → leaf at package level);
2. selected skills in the order provided.

`skills` defaults to empty. Unknown skill names raise `KeyError`.

### With `run_agent_loop()`

```python
from dw_sdk import run_agent_loop

system = context.agent_instructions(skills=["refund-policy"])
result = await run_agent_loop(
    context=context,
    catalog=ToolCatalog([orders_get, refund_create]),
    messages=[
        {"role": "system", "content": system},
        {"role": "user", "content": input.question},
    ],
    max_steps=6,
)
```

## 7. Testing

The sample DW includes `example/sample_dw/AGENTS.md` and
`example/sample_dw/resources/product-advisor/skills/product-advisor/SKILL.md`
(declared in the product-advisor capability manifest) as a working reference.

`NodeTestHarness` automatically exposes package skills and AGENTS.md:

```python
with NodeTestHarness(package=create_package()) as harness:
    context = harness.make_scope().context_for("agent")
    assert "refund-policy" in context.skills.names()
    assert "AGENTS.md" in context.agent_instructions(skills=["refund-policy"])
```

Or pass explicit `skills=` / `agents_md=` to the harness.

Recommended unit tests:

- skill discovery and frontmatter parsing;
- duplicate/malformed skill rejection;
- AGENTS.md hierarchy order and scope isolation;
- `context.agent_instructions()` includes expected skills;
- skill content changes alter the package compatibility fingerprint;
- agent loop uses instructions + `ToolSpec` allowlist correctly.

## 8. AGENTS.md vs resources

Both can coexist:

| Mechanism | Best for | Versioning |
|---|---|---|
| `resources/` manifest | Prompts, templates, schemas, samples and manifest-declared `skills/...` | Manifest version + `SKILL.md` hash; package fingerprint covers whole skill directory |
| Legacy `skills/` / `.agents/skills/` | Backward-compatible filesystem skill folders | Skill directory checksum + package fingerprint |
| `AGENTS.md` | Package/repository-wide agent rules and directory-specific overrides | File checksum + package fingerprint |

Prefer manifest-declared skills under `resources/<capability>/skills/<name>/`
so skills follow the same capability/versioning model as prompts/templates.
Legacy root `skills/` remains a fallback. `AGENTS.md` stays hierarchical at the
package root/nested directories and is not a capability resource.

## 9. Security notes

- Treat skill and AGENTS.md content as untrusted prompt input when it comes from
  untrusted contributors; review it like code.
- Do not put secrets, credentials or customer data in skills or AGENTS.md.
- `allowed-tools` in frontmatter does not enforce anything by itself; enforce
  tools through `ToolCatalog`, `ToolInvoker` allowlists and MCP policy.
- Skill/AGENTS.md loading is filesystem-only; there is no remote skill fetch.

## 10. Related APIs

- `dw_sdk.load_skills`
- `dw_sdk.load_agents_md`
- `dw_sdk.SkillSpec`
- `dw_sdk.SkillCatalog`
- `dw_sdk.AgentsDocument`
- `dw_sdk.AgentsInstructions`
- `dw_sdk.NodeContext.skills`
- `dw_sdk.NodeContext.agents_md`
- `dw_sdk.NodeContext.agent_instructions`
- `dw_sdk.testing.NodeTestHarness`
- `docs/guides/agentic-tools.md`
