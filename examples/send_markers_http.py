"""Sends markers to the running app from any Python program on the same computer. No extra package is needed.

Every other language that can send a web request works the same way.
"""
import json
import time
import urllib.request

APP = "http://127.0.0.1:8765/api/marker"


def mark(label: str, when: float | None = None, detail: str = "") -> dict:
    """Stores a marker. ``when`` is the moment of the event as ``time.time()``; without it, now."""
    body = json.dumps({"label": label, "time": when or time.time(), "detail": detail}).encode()
    request = urllib.request.Request(APP, body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=2) as answer:
        return json.load(answer)


if __name__ == "__main__":
    for k in range(5):
        answer = mark(f"stimulus {k + 1}", detail="from send_markers_http.py")
        print("recorded" if answer["recorded"] else "received, but no recording is running")
        time.sleep(1.0)
