"""Persistent MCP stdio JSON-RPC client and CLI helpers for holix-bench."""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any


def holix_bin() -> str:
    return os.environ.get("HOLIX_BIN", "holix")


def run_holix_cli(args: list[str], cwd: Path, timeout: int | None = None) -> tuple[str, float]:
    t0 = time.perf_counter()
    proc = subprocess.run(
        [holix_bin(), *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
        check=True,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return proc.stdout, elapsed_ms


def holix_version() -> str:
    proc = subprocess.run(
        [holix_bin(), "--version"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return proc.stdout.strip()


class PersistentHolixMcp:
    """Keeps a single `holix serve` stdio JSON-RPC session open across queries."""

    def __init__(self, cwd: Path) -> None:
        self.cwd = cwd
        self._next_id = 1
        self._stderr_lines: list[str] = []
        self._proc = subprocess.Popen(
            [holix_bin(), "serve"],
            cwd=str(cwd),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        self._stderr_thread = threading.Thread(target=self._drain_stderr, daemon=True)
        self._stderr_thread.start()
        self._initialize()

    def _drain_stderr(self) -> None:
        assert self._proc.stderr is not None
        for line in self._proc.stderr:
            self._stderr_lines.append(line.rstrip("\r\n"))

    def _send(self, msg: dict[str, Any]) -> None:
        assert self._proc.stdin is not None
        self._proc.stdin.write(json.dumps(msg) + "\n")
        self._proc.stdin.flush()

    def _recv(self) -> dict[str, Any]:
        assert self._proc.stdout is not None
        while True:
            line = self._proc.stdout.readline()
            if not line:
                stderr_tail = "\n".join(self._stderr_lines[-10:])
                raise RuntimeError(f"holix serve closed stdout unexpectedly.\n{stderr_tail}")
            stripped = line.strip()
            if not stripped:
                continue
            return json.loads(stripped)

    def _initialize(self) -> None:
        req_id = self._next_id
        self._next_id += 1
        self._send(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2026-07-28",
                    "capabilities": {},
                    "clientInfo": {"name": "holix-bench", "version": "0.1.0"},
                },
            }
        )
        resp = self._recv()
        if "error" in resp:
            raise RuntimeError(f"MCP initialize failed: {resp['error']}")
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})

    def call_tool(self, name: str, arguments: dict[str, Any]) -> tuple[dict[str, Any], float]:
        req_id = self._next_id
        self._next_id += 1
        t0 = time.perf_counter()
        self._send(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            }
        )
        resp = self._recv()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        if "error" in resp:
            raise RuntimeError(f"Tool {name} failed: {resp['error']}")
        content_text = resp["result"]["content"][0]["text"]
        return json.loads(content_text), elapsed_ms

    def close(self) -> None:
        if self._proc.stdin and not self._proc.stdin.closed:
            self._proc.stdin.close()
        self._proc.wait(timeout=10)

    def __enter__(self) -> PersistentHolixMcp:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()
