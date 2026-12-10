"""The self-model block: rebuilt from live state every turn (design/self-model.md).

Each turn the system prompt carries a `## Self` block assembled here —
environment (time, agent id, the live tool list) plus the `self/*` kv rows
(identity, persona, capabilities, learned), present only when set. Because
it is rebuilt from live state each turn, it cannot go stale. The context
waterfall caps it (SELF_MODEL_CAP) and drops it when the budget is tight.
"""

from datetime import datetime, timezone

from .library import doc_count
from .state.store import Store

SELF_PREFIX = "self/"
# kv keys whose rows make up the self block, in order.
SELF_KEYS = ("self/identity", "self/persona", "self/capabilities", "self/learned")


def self_model_block(store: Store, tool_names: list[str], agent_id: str = "five",
                     now: datetime | None = None, workspace=None) -> str:
    """Assemble the `## Self` markdown for one turn. Empty string when there
    is nothing to say (no tools, no self/* rows) — the builder skips it."""
    now = now or datetime.now(timezone.utc)
    lines = [
        "## Self",
        f"- time: {now.isoformat(timespec='seconds')}",
        f"- agent: {agent_id}",
        f"- tools: {', '.join(tool_names) if tool_names else '(none)'}",
    ]
    for key in SELF_KEYS:
        value = store.kv_get(key)
        if value:
            lines.append(f"- {key[len(SELF_PREFIX):]}: {value}")
    lines.append(f"- library: {doc_count(store)} docs")
    lines.append(f"- memory: {len(store.kv_list('memory/'))} facts")
    if workspace is not None:
        from .library import list_docs

        for d in list_docs(workspace)[:10]:
            lines.append(f"- library/{d['id']}: {d['title']}")
    learned = store.kv_list("self/learned/")
    for key in sorted(learned)[-5:]:
        lines.append(f"- learned: {learned[key]}")
    return "\n".join(lines)
