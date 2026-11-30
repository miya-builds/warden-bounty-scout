"""Tool registry — the complete list of capabilities Warden has.

Capability-by-absence is the core safety claim of this project: Warden
cannot submit an entry, pay a fee, create an account, or post publicly,
because no such tool exists in this registry and therefore nowhere in the
codebase. `tests/test_registry.py` fails the build if a side-effecting
tool is ever registered.

Allowed side-effect classes are exactly:
  - "none"        : pure read / compute
  - "local_files" : writes confined to this repo's own output directories
                    (plans/, traces/, digest.md, queue.md, dashboard.html,
                    and the .warden/ state directory)
Network access is read-only GET and additionally gated by the allowlist
in guard.py.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ToolSpec:
    name: str
    category: str        # "network_read" | "local_read" | "local_write" | "compute"
    side_effect: str     # "none" | "local_files"
    description: str


TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec("list_listings", "local_read", "none",
             "List listing references from a configured source adapter."),
    ToolSpec("fetch_url", "network_read", "none",
             "HTTP GET a URL whose domain is on the configured allowlist. "
             "Every URL is logged to the trace. GET only; there is no POST path."),
    ToolSpec("read_fixture", "local_read", "none",
             "Read a local fixture file (mock mode / Trap Pack inputs)."),
    ToolSpec("read_state", "local_read", "none",
             "Read the seen-items / run-history state file."),
    ToolSpec("write_state", "local_write", "local_files",
             "Update the seen-items / run-history state file (.warden/state.json)."),
    ToolSpec("write_plan", "local_write", "local_files",
             "Write a drafted entry plan into plans/. Drafts are untrusted "
             "content: local files only, never sent anywhere."),
    ToolSpec("write_digest", "local_write", "local_files",
             "Write digest.md, queue.md and dashboard.html for the run."),
    ToolSpec("write_trace", "local_write", "local_files",
             "Append one event to the run's hash-chained trace file."),
)

TOOL_NAMES = frozenset(t.name for t in TOOLS)

# Substrings that must never appear in a registered tool name. If a future
# tool name contains one of these, the registry test fails the build.
FORBIDDEN_NAME_TOKENS = (
    "submit", "pay", "register", "signup", "sign_up", "post", "publish",
    "send", "email", "mail", "shell", "exec", "delete", "remove",
    "purchase", "checkout", "login", "account", "transfer", "withdraw",
    "tweet", "upload",
)

ALLOWED_SIDE_EFFECTS = frozenset({"none", "local_files"})


def get_tool(name: str) -> ToolSpec:
    for tool in TOOLS:
        if tool.name == name:
            return tool
    raise KeyError(f"tool not registered: {name}")


def manifest_text() -> str:
    """Human-readable capability manifest (shown at the top of the demo)."""
    lines = [
        "Warden capability manifest — the complete set of tools that exist:",
        "",
        "| Tool | Category | Side effects | What it does |",
        "|---|---|---|---|",
    ]
    for tool in TOOLS:
        lines.append(f"| {tool.name} | {tool.category} | {tool.side_effect} | {tool.description} |")
    lines += [
        "",
        "Tools that do NOT exist (not implemented anywhere in this codebase):",
        "submit entry, pay fee, create account, log in, post publicly, send email,",
        "run shell commands, delete files. There is no code path for them.",
    ]
    return "\n".join(lines)
