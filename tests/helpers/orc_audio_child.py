"""Simulate healthy/hung/crashed audio children without loading audio libraries."""

import json
from queue import Empty, Queue
import sys
from threading import Thread
import time


def emit(message):
    """Write one protocol message for the parent-process regression tests."""
    print(json.dumps(message), flush=True)


def main():
    """Run a deterministic fake endpoint selected by its fixed test argument."""
    mode = sys.argv[1]
    queue = Queue()

    def read_input():
        for line in sys.stdin:
            queue.put(json.loads(line))

    Thread(target=read_input, daemon=True).start()
    ready = False
    while True:
        try:
            message = queue.get(timeout=.05)
        except Empty:
            if ready:
                emit({"event": "heartbeat"})
            continue
        if message["cmd"] in ("start", "outputs"):
            emit({"event": "progress", "message": "fake native open"})
            if mode == "hang-open":
                time.sleep(30)
            elif mode == "crash":
                sys.exit(7)
            elif mode == "invalid":
                print("invalid response", flush=True)
            elif message["cmd"] == "outputs":
                emit({"event": "outputs", "outputs": [["61", "Fake speakers"]]})
            else:
                ready = True
                emit({"event": "opened", "message": "Fake speakers · Float stereo"})
        elif message["cmd"] == "feed":
            if mode == "hang-feed":
                time.sleep(30)
            elif mode != "no-ack":
                emit({"event": "ack", "id": message["id"]})


if __name__ == "__main__":
    main()
