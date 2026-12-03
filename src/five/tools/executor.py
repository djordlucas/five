"""Tool execution. The process contract is language-agnostic: the tool's
entrypoint reads JSON args on stdin and writes its result to stdout; exit 0 =
ok, non-zero = error. Today only the LocalExecutor (subprocess) exists; the
rootless-podman executor lands with self-modification (step 6).
"""

import asyncio
import json
from pathlib import Path

# One tool call's wall-clock limit.
TOOL_TIMEOUT_S = 60.0


class ToolError(Exception):
    """A tool call failed; the message becomes the model's observation."""


class LocalExecutor:
    """Dev/test executor: run the tool as a subprocess with the workspace as cwd."""

    async def run(self, tool_dir: Path, args: dict, workspace: Path, timeout: float = TOOL_TIMEOUT_S) -> str:
        entry = tool_dir / "tool.py"
        if not entry.is_file():
            raise ToolError(f"no entrypoint {entry}")
        proc = await asyncio.create_subprocess_exec(
            "python3", str(entry),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=workspace,
        )
        try:
            out, err = await asyncio.wait_for(
                proc.communicate(json.dumps(args).encode()), timeout=timeout
            )
        except asyncio.TimeoutError:
            proc.kill()
            raise ToolError(f"timed out after {timeout:.0f}s")
        if proc.returncode != 0:
            raise ToolError((err or b"").decode(errors="replace").strip()[-2000:] or f"exit {proc.returncode}")
        return out.decode(errors="replace")
