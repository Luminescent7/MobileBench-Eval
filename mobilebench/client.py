"""HTTP policy boundary. One session per episode, one request per native step."""

import base64
import io
import json
import os
import uuid
from urllib.request import Request, ProxyHandler, build_opener

from .actions import validate_action


def request(url, path, payload=None, timeout=300):
    data = None if payload is None else json.dumps(payload, allow_nan=False).encode()
    req = Request(url.rstrip("/") + path, data, {"Content-Type": "application/json"})
    with build_opener(ProxyHandler({})).open(req, timeout=timeout) as response:
        return json.loads(response.read() or b"{}")


class AgentClient:
    def __init__(self):
        self.url = os.environ["MOBILEBENCH_AGENT_URL"]
        self.benchmark = os.environ["MOBILEBENCH_BENCHMARK"]
        self.session = None

    def reset(self, instruction, max_steps=None, tools=None, allow_user_interaction=False):
        self.close()
        self.step = 0
        self.tools = list(tools or [])
        self.ask = allow_user_interaction
        session = uuid.uuid4().hex
        payload = dict(
            session_id=session,
            benchmark=self.benchmark,
            instruction=instruction,
            tools=self.tools,
            allow_user_interaction=self.ask,
        )
        if max_steps is not None:
            payload["max_steps"] = max_steps
        request(self.url, "/reset", payload)
        self.session = session

    def act(self, screenshot, feedback=None):
        if not self.session:
            raise RuntimeError("No active policy session")
        if not isinstance(screenshot, bytes):
            stream = io.BytesIO()
            screenshot.save(stream, "PNG")
            screenshot = stream.getvalue()
        fmt = "jpeg" if screenshot.startswith(b"\xff\xd8") else "png"
        data = base64.b64encode(screenshot).decode("ascii")
        self.step += 1
        payload = dict(
            session_id=self.session,
            step=self.step,
            screenshot=f"data:image/{fmt};base64,{data}",
            feedback=feedback or {},
        )
        timeout = float(os.environ.get("MOBILEBENCH_AGENT_TIMEOUT", 300))
        action = request(self.url, "/act", payload, timeout=timeout)
        return validate_action(self.benchmark, action, self.tools, self.ask)

    def close(self):
        if self.session:
            session, self.session = self.session, None
            request(self.url, "/close", {"session_id": session}, timeout=15)
