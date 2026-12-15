import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from mobilebench.client import AgentClient
from mobilebench.actions import native_action, validate_action


def test_one_connection_per_task(monkeypatch):
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.path, req))
            self.send_response(200)
            self.end_headers()
            if self.path == "/act":
                self.wfile.write(b'{"action":"CLICK","point":[500,1000]}')
            else:
                self.wfile.write(b"{}")

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        monkeypatch.setenv("MOBILEBENCH_AGENT_URL", f"http://127.0.0.1:{server.server_port}")
        monkeypatch.setenv("MOBILEBENCH_BENCHMARK", "mobilegym")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            client = AgentClient()
            client.reset("goal")
            assert client.act(b"\xff\xd8test")["action"] == "CLICK"
            client.reset("next")
            client.close()
            client.close()
        finally:
            server.shutdown()
            thread.join()

    assert [p for p, _ in calls] == ["/reset", "/act", "/close", "/reset", "/close"]
    initial, act, close, second, _ = [x for _, x in calls]
    assert initial["session_id"] == act["session_id"] == close["session_id"] != second["session_id"]
    assert "max_steps" not in initial and act["step"] == 1
    assert act["screenshot"] == "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8test").decode()


def test_protocol():
    assert native_action("androidworld", {"action": "CLICK", "point": [1000, 0]}, (800, 600)) == {
        "action_type": "click",
        "x": 799,
        "y": 0,
    }
    swipe = {"action": "SWIPE", "point1": [0, 0], "point2": [0, 1000]}
    assert native_action("androidworld", swipe, (100, 200))["direction"] == "up"
    assert native_action("mobileworld", swipe, (100, 200))["direction"] == "down"
    for a in [
        {"action": "CLICK", "point": [1001, 2]},
        {"action": "BAD"},
        {"action": "MCP"},
        {"action": "ASK_USER", "value": "?"},
    ]:
        with pytest.raises(ValueError):
            validate_action("mobileworld", a)
    with pytest.raises(ValueError):
        validate_action("androidworld", {"action": "DRAG", "point1": [0, 0], "point2": [0, 2]})
    assert validate_action("mobilegym", {"action": "ANSWER", "value": "x"})["action"] == "ANSWER"
    with pytest.raises(ValueError):
        validate_action(
            "mobileworld", {"action": "MCP", "action_name": "bad", "action_json": {}}, [{"name": "valid"}]
        )
