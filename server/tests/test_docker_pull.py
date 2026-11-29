"""Pulling an image: Docker answers with a stream of progress messages, one per line."""

from __future__ import annotations

import pytest

from studiohub.docker import DockerError, EngineDocker

IMAGE = "ghcr.io/studioappsorg/mailstudio@sha256:" + "5" * 64

PROGRESS = (
    b'{"status":"Pulling from studioappsorg/mailstudio","id":"sha256:5555"}\r\n'
    b'{"status":"Pulling fs layer","progressDetail":{},"id":"a1b2c3"}\r\n'
    b'{"status":"Downloading","progressDetail":{"current":1024,"total":4096},"id":"a1b2c3"}\r\n'
    b'{"status":"Pull complete","progressDetail":{},"id":"a1b2c3"}\r\n'
    b'{"status":"Digest: sha256:5555"}\r\n'
    b'{"status":"Status: Downloaded newer image for ghcr.io/studioappsorg/mailstudio"}\r\n'
)


def engine(answer: bytes, calls: list[str]) -> EngineDocker:
    docker = EngineDocker("/nonexistent.sock")

    def raw(method: str, path: str, body: object = None, ok: tuple[int, ...] = (200,)) -> bytes:
        calls.append(f"{method} {path}")
        return answer

    docker._raw = raw  # type: ignore[method-assign]
    return docker


def test_a_pull_reads_the_whole_progress_stream() -> None:
    calls: list[str] = []
    engine(PROGRESS, calls).pull(IMAGE)
    assert calls == [
        "POST /images/create?fromImage=ghcr.io%2Fstudioappsorg%2Fmailstudio&tag=sha256%3A" + "5" * 64
    ]


def test_a_single_message_is_fine_too() -> None:
    engine(b'{"status":"Image is up to date"}\n', []).pull(IMAGE)
    engine(b"", []).pull(IMAGE)


def test_a_failed_download_in_the_stream_is_reported() -> None:
    answer = b"".join(PROGRESS.splitlines(keepends=True)[:2]) + (
        b'{"errorDetail":{"message":"denied: requested access to the resource is denied"},'
        b'"error":"denied: requested access to the resource is denied"}\r\n'
    )
    with pytest.raises(DockerError, match=r"Couldn.t download .*denied"):
        engine(answer, []).pull(IMAGE)
