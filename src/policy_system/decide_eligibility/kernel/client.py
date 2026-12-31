"""Start the local rules kernel, ask it questions, restart it if it dies."""

from __future__ import annotations

import atexit
import itertools
import json
import queue
import subprocess
import tempfile
import threading
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from policy_system.decide_eligibility.kernel.pack import unpack_pack
from policy_system.read_and_change_rules.rules_jawn_figures import RELEASE_LOCK_PATH, read_lock

_SERVER = Path(__file__).with_name("server.mjs")


class KernelUnavailable(RuntimeError):
    """The kernel cannot answer. Callers report this and never substitute another answer."""


class KernelError(ValueError):
    """The kernel refused the request."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


class Kernel:
    """One Node child process per instance. `ask` is safe to call from many threads."""

    def __init__(
        self,
        lock_path: Path = RELEASE_LOCK_PATH,
        node: str = "node",
        timeout: float = 20.0,
        command: Sequence[str] | None = None,
    ) -> None:
        self._lock_path = lock_path
        self._node = node
        self._timeout = timeout
        self._command = list(command) if command else None
        self._mutex = threading.Lock()
        self._ids = itertools.count(1)
        self._process: subprocess.Popen[str] | None = None
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._unpacked: tempfile.TemporaryDirectory[str] | None = None
        atexit.register(self.close)

    def ask(self, op: str, args: Mapping[str, Any]) -> Any:
        with self._mutex:
            request_id = next(self._ids)
            try:
                line = json.dumps(
                    {"id": request_id, "op": op, "args": dict(args)}, allow_nan=False
                )
            except ValueError as exc:
                raise KernelError(400, "bad_facts", f"The request is not valid JSON: {exc}") from exc
            line += "\n"
            failure = "no reply"
            for _attempt in range(2):
                try:
                    reply = self._exchange(line, request_id)
                except (OSError, ValueError, queue.Empty) as exc:
                    failure = str(exc) or type(exc).__name__
                    self._stop()
                    continue
                if reply["ok"]:
                    return reply["result"]
                error = reply["error"]
                raise KernelError(int(error["status"]), str(error["code"]), str(error["message"]))
            raise KernelUnavailable(f"The rules kernel is unavailable: {failure}")

    def release(self) -> dict[str, Any]:
        release = dict(self.ask("release", {}))
        lock = read_lock(self._lock_path)
        release["commit"] = lock["commit"]
        release["engine_sha256"] = lock["pack"]["engine_sha256"]
        return release

    def close(self) -> None:
        with self._mutex:
            self._stop()
            if self._unpacked is not None:
                self._unpacked.cleanup()
                self._unpacked = None

    def _server_command(self) -> list[str]:
        if self._command is not None:
            return self._command
        if self._unpacked is None:
            unpacked = tempfile.TemporaryDirectory(prefix="rules-kernel-")
            lock = read_lock(self._lock_path)
            # A lock or hash failure raises ValueError, so the kernel never starts on it.
            unpack_pack(lock, self._lock_path.parent, Path(unpacked.name) / "release")
            self._unpacked = unpacked
        return [self._node, str(_SERVER), str(Path(self._unpacked.name) / "release")]

    def _start(self) -> subprocess.Popen[str]:
        process = subprocess.Popen(
            self._server_command(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            encoding="utf-8",
        )
        lines: queue.Queue[str | None] = queue.Queue()

        def read() -> None:
            assert process.stdout is not None
            with process.stdout as stream:
                for text in stream:
                    lines.put(text)
            lines.put(None)

        threading.Thread(target=read, daemon=True).start()
        self._process, self._lines = process, lines
        if not self._next_message().get("ready"):
            raise ValueError("the kernel did not report ready")
        return process

    def _next_message(self) -> dict[str, Any]:
        line = self._lines.get(timeout=self._timeout)
        if line is None:
            raise OSError("the kernel process ended")
        message = json.loads(line)
        if not isinstance(message, dict):
            raise ValueError("the kernel sent a reply that is not an object")
        return message

    def _exchange(self, line: str, request_id: int) -> dict[str, Any]:
        process = self._process
        if process is None or process.poll() is not None:
            self._stop()
            process = self._start()
        assert process.stdin is not None
        # A process that stops reading blocks the write, so killing it is the write's time limit.
        watchdog = threading.Timer(self._timeout, process.kill)
        watchdog.start()
        try:
            process.stdin.write(line)
            process.stdin.flush()
        finally:
            watchdog.cancel()
        reply = self._next_message()
        if reply.get("id") != request_id:
            raise ValueError("the kernel answered a different request")
        return reply

    def _stop(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        process.kill()
        process.wait()
        if process.stdin is not None:
            try:
                process.stdin.close()
            except OSError:
                pass  # the pipe broke with the process
