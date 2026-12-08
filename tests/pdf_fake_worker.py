"""A stand-in PDF worker that speaks the real protocol but misbehaves on request.

Run as ``python tests/pdf_fake_worker.py MODE``. Modes:

- ``echo``: says ready, then answers each request with what it received (its length and
  SHA-256), and on request ``b"hang"`` sleeps, on ``b"crash"`` exits without answering, on
  ``b"huge"`` sends a reply far over any limit.
- ``never-ready``: never says ready.
- ``no-read``: says ready but never reads a request.
"""

import hashlib
import os
import sys
import time

from filedora.documents.worker import encode_reply, read_message, write_message


def main() -> None:
    mode = sys.argv[1]
    stdin, stdout = sys.stdin.buffer, sys.stdout.buffer
    if mode == "never-ready":
        time.sleep(60)
        return
    write_message(stdout, b"ready")
    if mode == "no-read":
        time.sleep(60)
        return
    while True:
        data = read_message(stdin, max_bytes=64 * 1024 * 1024)
        if data is None:
            return
        if data == b"hang":
            time.sleep(60)
        elif data == b"crash":
            os._exit(3)
        elif data == b"huge":
            write_message(stdout, encode_reply("ok", "x" * (8 * 1024 * 1024)))
        else:
            digest = hashlib.sha256(data).hexdigest()
            write_message(stdout, encode_reply("ok", f"received {len(data)} {digest}"))


if __name__ == "__main__":
    main()
