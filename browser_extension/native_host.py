"""Chrome native messaging host: accepts one limited, explicit page capture."""
import json
import os
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.services.browser_capture import save_capture

ALLOWED_ORIGIN = "chrome-extension://ffnclgibkfidnmljhkdddicgkmlgdoml/"
MAX_MESSAGE = 20_000


def read_exact(stream, size):
    result = b""
    while len(result) < size:
        chunk = stream.read(size - len(result))
        if not chunk:
            raise ValueError("Incomplete message.")
        result += chunk
    return result


def run(stream_in, stream_out, origin):
    try:
        if origin != ALLOWED_ORIGIN:
            raise ValueError("This browser connection is not authorized.")
        size = struct.unpack("=I", read_exact(stream_in, 4))[0]
        if size > MAX_MESSAGE:
            raise ValueError("Page capture is too long.")
        payload = json.loads(read_exact(stream_in, size).decode("utf-8"))
        save_capture(payload)
        result = {"ok": True}
    except (ValueError, UnicodeError, json.JSONDecodeError) as error:
        result = {"ok": False, "error": str(error)[:200]}
    except Exception:
        result = {"ok": False, "error": "Harvey could not save this page locally."}
    encoded = json.dumps(result, ensure_ascii=False).encode("utf-8")
    stream_out.write(struct.pack("=I", len(encoded)) + encoded)
    stream_out.flush()


if __name__ == "__main__":
    if os.name == "nt":
        import msvcrt
        msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
        msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)
    run(sys.stdin.buffer, sys.stdout.buffer, sys.argv[1] if len(sys.argv) > 1 else "")
