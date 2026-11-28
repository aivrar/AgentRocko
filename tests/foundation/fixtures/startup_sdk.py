"""Offline Claude SDK double. Exercise its string/stream write ordering with real vendor pipes."""
import asyncio
import contextlib
import hashlib
import json
import os
import subprocess
import sys
import time
from types import SimpleNamespace


ClaudeAgentOptions = SimpleNamespace
AssistantMessage = ()


class SystemMessage:
    subtype = "status"


class ResultMessage:
    terminal_reason = "end_turn"
    subtype = "success"
    is_error = False
    num_turns = 1
    usage = {}


async def query(*, prompt, options):
    # As in claude-agent-sdk 0.2.160, _internal/client.py after initialize:
    # a string is written before receive_messages; an iterable is sent by a separate task.
    # The SDK reader can queue 100 messages. A vendor printing a burst before reading input
    # will eventually block even though the SDK started its reader before writing the prompt.
    vendor = subprocess.Popen([sys.executable, "-I", __file__, "vendor"], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE)
    queue = asyncio.Queue(maxsize=100)

    async def read():
        while line := await asyncio.to_thread(vendor.stdout.readline):
            await queue.put(line)
        await queue.put(None)

    async def send(message):
        await asyncio.to_thread(vendor.stdin.write, json.dumps(message).encode() + b"\n")
        await asyncio.to_thread(vendor.stdin.flush)

    async def stream():
        async for message in prompt:
            if os.environ.get("FIXTURE_REJECT_WRITE"):
                raise BrokenPipeError("offline vendor refused the write")
            await send(message)

    reader = asyncio.create_task(read())
    writer = None
    try:
        async with asyncio.timeout(3):
            if isinstance(prompt, str):
                await send({"message": {"role": "user", "content": prompt}})
            else:
                if os.environ.get("FIXTURE_REJECT_WRITE"):
                    await stream()
                else:
                    writer = asyncio.create_task(stream())
            while line := await queue.get():
                if line.startswith(b"event "):
                    yield SystemMessage()
                else:
                    if writer:
                        await writer  # Final reply acknowledges the write; startup events can precede it.
                    result = ResultMessage()
                    result.result = line.decode().strip()
                    yield result
            if writer:
                await writer
    finally:
        vendor.kill()
        vendor.wait(timeout=3)
        for task in (reader, writer):
            if task:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, BrokenPipeError, OSError):
                    await task
        vendor.stdout.close()
        vendor.stdin.close()


if __name__ == "__main__":
    for _ in range(int(os.environ.get("FIXTURE_STARTUP_EVENTS", 0))):
        sys.stdout.buffer.write(b"event " + b"." * 8192 + b"\n")
    sys.stdout.buffer.flush()
    text = json.loads(sys.stdin.buffer.readline())["message"]["content"]
    print(hashlib.sha256(text.encode()).hexdigest(), flush=True)
elif os.environ.get("FIXTURE_IMPORT_SECONDS"):
    time.sleep(int(os.environ["FIXTURE_IMPORT_SECONDS"]))
