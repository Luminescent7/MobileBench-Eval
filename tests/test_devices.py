"""Optional hardware acceptance checks. These scripted actions are not model scores."""

import json
import os
from pathlib import Path
import subprocess
import sys
import threading

import pytest

from examples.mock_agent import Handler, ThreadingHTTPServer
from mobilebench import androidworld, mobileworld

ROOT = Path(__file__).resolve().parents[1]
DONE = {"action": "COMPLETE"}


def actions(goal):
    if "Open the contacts app." in goal:
        return [
            {"action": "AWAKE", "value": "contacts"},
            {"action": "WAIT"},
            {"action": "CLICK", "point": [500, 544]},
            DONE,
        ]
    if "longest distance" in goal:
        return [{"action": "ANSWER", "value": "-999"}]
    if "Reply to Daniel" in goal:
        return [DONE]
    if "sunflowers" in goal:
        taps = [(250, 600), (408, 432), (908, 2240), (240, 1380), (265, 1120), (270, 205)]
        return [
            {"action": "AWAKE", "value": "Gallery"},
            *({"action": "CLICK", "point": [1000 * x / 1079, 1000 * y / 2399]} for x, y in taps),
            {"action": "HOME"},
            DONE,
        ]
    raise ValueError("Unexpected task instruction")


@pytest.mark.parametrize(
    "bench,positive,negative",
    [
        ("androidworld", "OpenAppTaskEval", "SportsTrackerLongestDistanceActivity"),
        ("mobileworld", "ChangeWallpaperTask", "AcceptMeetingTask"),
        ("mobilegym", None, "clock.ToggleAlarm"),
    ],
)
def test_device(tmp_path, bench, positive, negative):
    if os.environ.get("MOBILEBENCH_DEVICE") != bench:
        pytest.skip("Set MOBILEBENCH_DEVICE to run a specific device integration test")
    sessions = {}

    def policy(path, req):
        session = req["session_id"]
        if path == "/reset":
            sessions[session] = [DONE] if bench == "mobilegym" else actions(req["instruction"])
        elif path == "/act":
            assert req["screenshot"].startswith("data:image/")
            return sessions[session][req["step"] - 1]
        else:
            sessions.pop(session)
        return {"ok": True}

    run = tmp_path / bench
    cmd = [
        sys.executable,
        str(ROOT / "evaluate.py"),
        bench,
        "--output",
        str(run),
        "--task",
        negative,
        "--agent-name",
        "scripted-control",
    ]
    if positive:
        cmd.extend(["--task", positive])
    else:
        cmd.extend(["--parallel", "1"])
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http:
        http.policy = policy
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            subprocess.run([*cmd, "--agent-url", f"http://127.0.0.1:{http.server_port}"], check=True)
        finally:
            http.shutdown()
            thread.join()
    assert not sessions
    report = json.loads((run / "summary.json").read_text())
    assert report["error"] == 0 and report["complete"]
    if positive:
        module = androidworld if bench == "androidworld" else mobileworld
        assert module.read_native(run / "native")["scores"] == {positive: 1, negative: 0}
    else:
        assert report["success_rate"] == 0
    subprocess.run([*cmd, "--resume", str(run)], check=True)
