"""Run Windows' installed speech recognizer without uploading audio."""
import asyncio
import json
from pathlib import Path
import subprocess

BACKEND = Path(__file__).resolve().parents[2]
SCRIPT = BACKEND / "scripts" / "windows_speech.py"


async def transcribe_windows(request):
    process = await asyncio.create_subprocess_exec(
        str(BACKEND / ".venv" / "Scripts" / "python.exe"),
        str(SCRIPT),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    communication = asyncio.create_task(process.communicate())
    try:
        for _ in range(225):
            done, _ = await asyncio.wait({communication}, timeout=0.2)
            if done:
                stdout, _stderr = communication.result()
                if process.returncode:
                    raise ValueError("Windows speech recognition could not access the microphone.")
                result = json.loads(stdout.decode("utf-8-sig"))
                return str(result or "").strip()[:1000]
            if await request.is_disconnected():
                raise asyncio.CancelledError()
        raise ValueError("Windows speech recognition timed out.")
    finally:
        if process.returncode is None:
            process.kill()
        await process.wait()
        if not communication.done():
            communication.cancel()
