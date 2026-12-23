# Sample DW Agent Instructions

- Use versioned package resources for prompts, instructions, templates and schemas.
- Call side-effecting tools through `NodeContext.call_tool()` so cancellation fencing
  and idempotency keys are applied.
- Keep business facts grounded in tool results or supplied artifacts.
- Do not expose secrets, raw prompts or raw customer payloads in logs or errors.
- Use `skills` for reusable task-specific instructions and `AGENTS.md` for
  repository/package-wide rules.
