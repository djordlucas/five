"""Tool execution. The process contract is language-agnostic: the tool's
entrypoint reads JSON args on stdin and writes its result to stdout; exit 0 =
ok, non-zero = error. Today only the LocalExecutor (subprocess) exists; the
rootless-podman executor lands with self-modification (step 6).
"""

import asyncio
import shutil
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

    async def reap_orphans(self) -> int:
        """No containers in local mode."""
        return 0


# Where the rootless podman socket is mounted inside the five container.
PODMAN_SOCKET_ENV = "PODMAN_SOCKET"
DEFAULT_PODMAN_SOCKET = "/run/podman/podman.sock"


class PodmanExecutor:
    """Production executor: one rootless podman container per tool call.

    The five container reaches podman through the mounted rootless socket
    (PODMAN_SOCKET, default /run/podman/podman.sock) and the podman CLI
    installed in the runtime image. Builds (image per tool) happen only at
    approval time and may use the network; runtime containers get none.
    """

    def __init__(self, url: str | None = None) -> None:
        import os

        # A full --url (e.g. tcp://host.containers.internal:23755 when a
        # forwarder bridges the machine socket), else the unix socket path.
        self.url = url or os.environ.get("FIVE_PODMAN_URL") or f"unix://{os.environ.get(PODMAN_SOCKET_ENV, DEFAULT_PODMAN_SOCKET)}"
        self._podman = ["podman", "--url", self.url]

    async def build_image(self, tool_dir: Path, tag: str) -> None:
        """Build the tool's image from source (network allowed here only)."""
        import tempfile

        ctx = Path(tempfile.mkdtemp(prefix="five-build-"))
        try:
            shutil.copytree(tool_dir, ctx, dirs_exist_ok=True)
            containerfile = ctx / "Containerfile"
            libs = sorted((tool_dir.parent.parent / "libs").glob("*/")) if (tool_dir.parent.parent / "libs").is_dir() else []
            lines = ["FROM python:3.14-slim", "WORKDIR /tool"]
            for lib in libs:
                lines.append(f"COPY libs/{lib.name} /libs/{lib.name}")
            if (ctx / "requirements.txt").is_file():
                lines.append("COPY requirements.txt .")
                lines.append("RUN pip install --no-cache-dir -r requirements.txt" + "".join(f" /libs/{l.name}" for l in libs))
            elif libs:
                lines.append("RUN pip install --no-cache-dir " + " ".join(f"/libs/{l.name}" for l in libs))
            lines.append("COPY . .")
            lines.append('ENTRYPOINT ["python3", "tool.py"]')
            containerfile.write_text("\n".join(lines) + "\n")
            proc = await asyncio.create_subprocess_exec(
                *self._podman, "build", "-t", tag, "-f", str(containerfile), str(ctx),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            )
            out, _ = await proc.communicate()
            if proc.returncode != 0:
                raise ToolError(f"image build failed: {out.decode(errors='replace')[-1000:]}")
        finally:
            shutil.rmtree(ctx, ignore_errors=True)

    async def run(self, tool_dir: Path, args: dict, workspace: Path, timeout: float = TOOL_TIMEOUT_S) -> str:
        tag = f"five-tool-{tool_dir.name}:latest"
        proc = await asyncio.create_subprocess_exec(
            *self._podman, "run", "--rm",
            "--label", "five.tool=true",
            "--network", "none",
            "--read-only",
            "--memory", "512m", "--cpus", "1",
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "-v", f"{workspace}:/workspace:rw",
            "-w", "/workspace",
            tag,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        try:
            out, err = await asyncio.wait_for(proc.communicate(json.dumps(args).encode()), timeout=timeout)
        except asyncio.TimeoutError:
            proc.kill()
            raise ToolError(f"timed out after {timeout:.0f}s")
        if proc.returncode != 0:
            raise ToolError((err or b"").decode(errors="replace").strip()[-2000:] or f"exit {proc.returncode}")
        return out.decode(errors="replace")

    async def reap_orphans(self) -> int:
        """Remove exited five tool containers — e.g. whose turn was cancelled
        mid-run, so `--rm` never got to clean up. Returns how many were removed."""
        try:
            proc = await asyncio.create_subprocess_exec(
                *self._podman, "ps", "-a", "-q",
                "--filter", "label=five.tool=true", "--filter", "status=exited",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            )
            out, _ = await proc.communicate()
            ids = [line for line in out.decode(errors="replace").split() if line]
            for cid in ids:
                await asyncio.create_subprocess_exec(
                    *self._podman, "rm", "-f", cid,
                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                )
            return len(ids)
        except Exception:
            # Reaping is best-effort: podman being down must not break the tick.
            return 0
