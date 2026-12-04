"""Self-modification: the model can define tools; they are staged, trialed in
a copy of the workspace, approved by a human, then hot-activated.

Flow: define_tool(name, source, test_input, manifest) →
  stage to .five/staging/<id>/ → trial run in a workspace copy →
  approvals row (pending) → POST /api/v1/approvals/{id} →
  approved: move to .five/tools/<name>/ + registry.reload (+ podman image
  build in production) · refused: staging deleted.
Every step is journaled; rollback = the previous tool dir content is kept
in the journal payload.
"""

import json
import shutil
import tempfile
import uuid
from pathlib import Path

from ..state.journal import Journal, utcnow
from ..state.store import Store
from .executor import LocalExecutor, PodmanExecutor, ToolError

STAGING = "staging"
TOOLS = "tools"
# Trial must finish within this; the workspace copy is capped at this size.
TRIAL_TIMEOUT_S = 60.0
MAX_WORKSPACE_COPY_BYTES = 512 * 1024 * 1024


class SelfModification:
    def __init__(self, workspace: Path, store: Store, journal: Journal | None,
                 executor, registry) -> None:
        self.workspace = workspace
        self.store = store
        self.journal = journal
        self.executor = executor  # LocalExecutor (dev/test) or PodmanExecutor (prod)
        self.registry = registry
        self.home = workspace / ".five"

    # -- define_tool (called by the model) --

    async def define_tool(self, args: dict) -> str:
        name = args.get("name", "")
        source = args.get("source", "")
        test_input = args.get("test_input", {})
        manifest = args.get("manifest", {})
        if not name or not source:
            raise ToolError("name and source are required")
        if not name.replace("-", "").replace("_", "").isalnum():
            raise ToolError(f"bad tool name {name!r}")
        manifest.setdefault("name", name)
        manifest.setdefault("description", args.get("description", ""))
        manifest.setdefault("parameters", {"type": "object", "properties": {}})
        manifest.setdefault("language", "python")

        approval_id = uuid.uuid4().hex[:12]
        staging = self.home / STAGING / approval_id
        staging.mkdir(parents=True, exist_ok=True)
        (staging / "tool.py").write_text(source)
        (staging / "manifest.json").write_text(json.dumps(manifest, indent=2))
        if args.get("requirements"):
            (staging / "requirements.txt").write_text(args["requirements"])

        # Trial in a copy of the workspace (bounded).
        trial_ws = Path(tempfile.mkdtemp(prefix="five-trial-"))
        try:
            shutil.copytree(self.workspace, trial_ws, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns(".five"))
            size = sum(p.stat().st_size for p in trial_ws.rglob("*") if p.is_file())
            if size > MAX_WORKSPACE_COPY_BYTES:
                raise ToolError(f"workspace copy too large to trial ({size} bytes)")
            out = await self.executor.run(staging, test_input, trial_ws, timeout=TRIAL_TIMEOUT_S)
        except ToolError as err:
            shutil.rmtree(staging, ignore_errors=True)
            if self.journal:
                self.journal.append("five", 0, f"define:{name}", "tool_trial", {"ok": False, "error": str(err)})
            raise
        finally:
            shutil.rmtree(trial_ws, ignore_errors=True)

        self.store.approvals_create(approval_id, name, (staging / "tool.py").read_text(), manifest)
        if self.journal:
            self.journal.append("five", 0, f"define:{name}", "tool_trial",
                                {"ok": True, "output": out[:500], "approvalId": approval_id})
        return (f"Tool {name!r} staged and trialed OK (output: {out[:200]!r}). "
                f"Awaiting human approval: {approval_id}")

    # -- approvals API --

    def pending(self) -> list[dict]:
        return self.store.approvals_list("pending")

    async def decide(self, approval_id: str, decision: str, by: str = "person") -> dict:
        row = self.store.approvals_get(approval_id)
        if not row or row["status"] != "pending":
            raise ToolError(f"no pending approval {approval_id}")
        if decision not in ("approved", "refused"):
            raise ToolError("decision must be approved or refused")
        self.store.approvals_decide(approval_id, decision, by, utcnow())
        staging = self.home / STAGING / approval_id
        if decision == "approved" and staging.is_dir():
            # rollback: keep the previous version in the journal
            target = self.home / TOOLS / row["tool"]
            if target.exists() and self.journal:
                prev = {p.name: p.read_text(errors="replace") for p in target.iterdir() if p.is_file()}
                self.journal.append("five", 0, f"activate:{row['tool']}", "tool_activated",
                                    {"previous": prev}, )
            shutil.rmtree(target, ignore_errors=True)
            shutil.move(str(staging), str(target))
            if hasattr(self.executor, "build_image"):
                await self.executor.build_image(target, f"five-tool-{row['tool']}:latest")
            self.registry.reload_workspace_tools()
        elif decision == "refused":
            shutil.rmtree(staging, ignore_errors=True)
        if self.journal:
            self.journal.append("five", 0, f"approve:{approval_id}", "approval_decided",
                                {"tool": row["tool"], "decision": decision, "by": by})
        return {"id": approval_id, "tool": row["tool"], "decision": decision}
