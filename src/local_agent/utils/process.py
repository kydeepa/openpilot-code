"""Helpers for safely collecting subprocess output."""

from __future__ import annotations

import asyncio


async def read_capped_output(stream: asyncio.StreamReader, max_bytes: int) -> tuple[bytes, bool]:
    """Drain a subprocess stream while retaining only its final ``max_bytes``.

    Keeping the tail preserves the useful error or test summary usually emitted
    at process exit, while draining the full stream prevents child processes
    from blocking on a full pipe. Memory use stays bounded regardless of output.
    """
    if max_bytes < 1:
        raise ValueError("max_bytes must be positive")

    chunks: list[bytes] = []
    size = 0
    truncated = False
    while chunk := await stream.read(8192):
        chunks.append(chunk)
        size += len(chunk)
        if size > max_bytes:
            truncated = True
            excess = size - max_bytes
            while excess and chunks:
                first = chunks[0]
                if len(first) <= excess:
                    excess -= len(first)
                    size -= len(chunks.pop(0))
                else:
                    chunks[0] = first[excess:]
                    size -= excess
                    excess = 0
    return b"".join(chunks), truncated
