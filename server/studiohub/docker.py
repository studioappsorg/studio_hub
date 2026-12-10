"""The little of Docker's Engine API the runner needs, over its Unix socket.

Kept behind the `Docker` protocol so the runner can be tested without Docker, and so
another container runtime could stand in later.
"""

from __future__ import annotations

import http.client
import json
import socket
import urllib.parse
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class Container:
    name: str
    image: str
    env: dict[str, str]
    binds: list[str]
    network: str
    running: bool = False
    aliases: list[str] = field(default_factory=list)
    user: str = ""
    ports: list[tuple[int, int]] = field(default_factory=list)


class Docker(Protocol):
    def pull(self, image: str) -> None: ...
    def create(
        self, name: str, image: str, env: dict[str, str], binds: list[str], network: str,
        aliases: list[str] | None = None, user: str = "", ports: list[tuple[int, int]] | None = None,
    ) -> None: ...  # fmt: skip
    def start(self, name: str) -> None: ...
    def stop(self, name: str) -> None: ...
    def remove(self, name: str) -> None: ...
    def exists(self, name: str) -> bool: ...
    def exec(self, name: str, command: list[str]) -> tuple[int, str]: ...


class Inspector(Protocol):
    """Read-only views of a container, for health and logs (F3). Never runs anything in it."""

    def inspect(self, name: str) -> dict[str, Any] | None: ...
    def logs(self, name: str, lines: int) -> str: ...


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: str) -> None:
        super().__init__("localhost", timeout=300)
        self.socket_path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(300)
        self.sock.connect(self.socket_path)


class DockerError(RuntimeError):
    pass


class EngineDocker:
    """Talks to dockerd through /var/run/docker.sock (mounted into the hub's container)."""

    API = "/v1.43"

    def __init__(self, socket_path: str) -> None:
        self.socket_path = socket_path

    def _raw(self, method: str, path: str, body: Any = None, ok: tuple[int, ...] = (200, 201, 204)) -> bytes:
        conn = _UnixConnection(self.socket_path)
        try:
            payload = json.dumps(body).encode() if body is not None else None
            headers = {"Content-Type": "application/json"} if payload is not None else {}
            conn.request(method, self.API + path, body=payload, headers=headers)
            response = conn.getresponse()
            data = response.read()
            if response.status not in ok:
                raise DockerError(f"{method} {path}: {response.status} {data[:300].decode(errors='replace')}")
            return data
        finally:
            conn.close()

    def _request(
        self, method: str, path: str, body: Any = None, ok: tuple[int, ...] = (200, 201, 204)
    ) -> Any:
        data = self._raw(method, path, body, ok)
        return json.loads(data) if data.strip().startswith((b"{", b"[")) else None

    def pull(self, image: str) -> None:
        name, _, digest = image.partition("@")
        query = urllib.parse.urlencode({"fromImage": name, "tag": digest} if digest else {"fromImage": image})
        # Docker answers a pull with a stream of progress messages, one JSON object per line,
        # and reports a failed download as a message in that stream, not as an HTTP error.
        _pull_problem(self._raw("POST", f"/images/create?{query}"), image)

    def create(
        self, name: str, image: str, env: dict[str, str], binds: list[str], network: str,
        aliases: list[str] | None = None, user: str = "", ports: list[tuple[int, int]] | None = None,
    ) -> None:  # fmt: skip
        body: dict[str, Any] = {
            "Image": image,
            "Env": [f"{k}={v}" for k, v in env.items()],
            "HostConfig": {
                "Binds": binds,
                "NetworkMode": network,
                "RestartPolicy": {"Name": "unless-stopped"},
                "SecurityOpt": ["no-new-privileges:true"],
            },
        }
        if user:
            body["User"] = user
        if ports:
            # (host, container) pairs, published on every address: mail clients reach these directly.
            body["ExposedPorts"] = {f"{c}/tcp": {} for _, c in ports}
            body["HostConfig"]["PortBindings"] = {f"{c}/tcp": [{"HostPort": str(h)}] for h, c in ports}
        if aliases:
            body["NetworkingConfig"] = {"EndpointsConfig": {network: {"Aliases": aliases}}}
        self._request("POST", f"/containers/create?name={urllib.parse.quote(name)}", body)

    def start(self, name: str) -> None:
        self._request("POST", f"/containers/{urllib.parse.quote(name)}/start", ok=(204, 304))

    def stop(self, name: str) -> None:
        self._request("POST", f"/containers/{urllib.parse.quote(name)}/stop?t=20", ok=(204, 304, 404))

    def remove(self, name: str) -> None:
        self._request("DELETE", f"/containers/{urllib.parse.quote(name)}?force=true", ok=(204, 404))

    def exists(self, name: str) -> bool:
        try:
            self._request("GET", f"/containers/{urllib.parse.quote(name)}/json")
            return True
        except DockerError:
            return False

    def exec(self, name: str, command: list[str]) -> tuple[int, str]:
        """Runs `command` in a running container, like `docker exec`: (exit code, its output)."""
        created = self._request(
            "POST",
            f"/containers/{urllib.parse.quote(name)}/exec",
            {"Cmd": command, "AttachStdout": True, "AttachStderr": True},
        )
        exec_id = urllib.parse.quote(created["Id"])
        stream = self._raw("POST", f"/exec/{exec_id}/start", {"Detach": False, "Tty": False})
        code = self._request("GET", f"/exec/{exec_id}/json")["ExitCode"]
        return int(code if code is not None else 1), _demux(stream)

    def inspect(self, name: str) -> dict[str, Any] | None:
        """State, restarts and memory, or None if there's no such container."""
        quoted = urllib.parse.quote(name)
        try:
            info = self._request("GET", f"/containers/{quoted}/json")
        except DockerError:
            return None
        state = info.get("State") or {}
        found: dict[str, Any] = {
            "state": state.get("Status", ""),
            "restarts": int(info.get("RestartCount") or 0),
            "started_at": state.get("StartedAt", ""),
            "exit_code": state.get("ExitCode"),
        }
        if state.get("Running"):
            try:
                stats = self._request("GET", f"/containers/{quoted}/stats?stream=false&one-shot=true")
                memory = stats.get("memory_stats") or {}
                found["memory_mb"] = round(int(memory.get("usage") or 0) / 1_048_576)
                cpu, pre = stats.get("cpu_stats") or {}, stats.get("precpu_stats") or {}
                used = cpu.get("cpu_usage", {}).get("total_usage", 0) - pre.get("cpu_usage", {}).get(
                    "total_usage", 0
                )
                total = cpu.get("system_cpu_usage", 0) - pre.get("system_cpu_usage", 0)
                cpus = cpu.get("online_cpus") or 1
                found["cpu_percent"] = round(used / total * cpus * 100, 1) if total > 0 else 0.0
            except DockerError:
                pass
        return found

    def logs(self, name: str, lines: int) -> str:
        """The last `lines` lines of its output, with times."""
        quoted = urllib.parse.quote(name)
        stream = self._raw(
            "GET", f"/containers/{quoted}/logs?stdout=1&stderr=1&timestamps=1&tail={int(lines)}"
        )
        return _demux(stream)


def _pull_problem(stream: bytes, image: str) -> None:
    """Raise DockerError if a pull's progress stream reports an error."""
    for line in stream.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue  # not a progress message: nothing to report
        if isinstance(message, dict) and (message.get("error") or message.get("errorDetail")):
            detail = message.get("error") or message["errorDetail"].get("message", "")
            raise DockerError(f"Couldn't download {image}: {detail}")


def _demux(stream: bytes) -> str:
    """Docker's attach stream: frames of an 8-byte header (stream, 0, 0, 0, size) then the data."""
    out, at = bytearray(), 0
    while at + 8 <= len(stream):
        size = int.from_bytes(stream[at + 4 : at + 8], "big")
        out += stream[at + 8 : at + 8 + size]
        at += 8 + size
    return out.decode(errors="replace")


@dataclass
class FakeDocker:
    """An in-memory Docker for tests: records what the runner asked for."""

    containers: dict[str, Container] = field(default_factory=dict)
    pulled: list[str] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)
    exec_result: tuple[int, str] = (0, "")
    """What every exec answers; set it to (1, "…") to have Caddy refuse a configuration."""
    log_text: str = ""

    def pull(self, image: str) -> None:
        self.calls.append(f"pull {image}")
        self.pulled.append(image)

    def create(
        self, name: str, image: str, env: dict[str, str], binds: list[str], network: str,
        aliases: list[str] | None = None, user: str = "", ports: list[tuple[int, int]] | None = None,
    ) -> None:  # fmt: skip
        self.calls.append(f"create {name}")
        if name in self.containers:
            raise DockerError(f"{name} already exists")
        self.containers[name] = Container(
            name, image, env, binds, network, aliases=list(aliases or []), user=user, ports=list(ports or [])
        )

    def start(self, name: str) -> None:
        self.calls.append(f"start {name}")
        self.containers[name].running = True

    def stop(self, name: str) -> None:
        self.calls.append(f"stop {name}")
        if name in self.containers:
            self.containers[name].running = False

    def remove(self, name: str) -> None:
        self.calls.append(f"remove {name}")
        self.containers.pop(name, None)

    def exists(self, name: str) -> bool:
        return name in self.containers

    def exec(self, name: str, command: list[str]) -> tuple[int, str]:
        self.calls.append(f"exec {name} {' '.join(command)}")
        return self.exec_result

    def inspect(self, name: str) -> dict[str, Any] | None:
        found = self.containers.get(name)
        if found is None:
            return None
        return {"state": "running" if found.running else "exited", "restarts": 0, "memory_mb": 50}

    def logs(self, name: str, lines: int) -> str:
        return "\n".join(self.log_text.splitlines()[-lines:])
