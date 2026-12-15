"""Single multimodal model via an OpenAI-compatible chat completions endpoint."""

import json
import os
from urllib.request import Request, urlopen

from mock_agent import serve

sessions = {}
system = """Control the phone one action per screenshot. Return one JSON object and no other text.
Examples: {"action":"CLICK","point":[500,200]}, {"action":"SWIPE","point1":[500,850],"point2":[500,200]},
{"action":"TYPE","value":"text"}, {"action":"AWAKE","value":"app"}, {"action":"ANSWER","value":"answer"}.
Coordinates range 0..1000. Other action names: BACK, HOME, ENTER, WAIT, COMPLETE, ABORT.
Use COMPLETE only when the goal is achieved. Follow any on-screen answer sheet instructions.
On MobileWorld with permitted tools you may use MCP with action_name and action_json;
only when explicitly allowed use ASK_USER with value."""


def policy(path, req):
    sid = req["session_id"]
    if path == "/reset":
        sessions[sid] = [json.dumps({k: v for k, v in req.items() if k != "session_id"}, ensure_ascii=False)]
        return {"ok": True}
    if path == "/close":
        sessions.pop(sid, None)
        return {"ok": True}
    history = sessions[sid]
    text = "\n".join([history[0], *history[1:][-8:], json.dumps(req.get("feedback", {}), ensure_ascii=False)])
    messages = [
        {"role": "system", "content": system},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": text},
                {"type": "image_url", "image_url": {"url": req["screenshot"]}},
            ],
        },
    ]
    body = json.dumps(dict(model=os.environ["MODEL"], messages=messages, temperature=0)).encode()
    headers = {"Content-Type": "application/json"}
    if key := os.environ.get("OPENAI_API_KEY"):
        headers["Authorization"] = "Bearer " + key
    url = os.environ["OPENAI_BASE_URL"].rstrip("/") + "/chat/completions"
    with urlopen(Request(url, body, headers), timeout=270) as response:
        content = json.load(response)["choices"][0]["message"]["content"]
    action = json.loads(content)
    history.append(content)
    return action


if __name__ == "__main__":
    serve(policy)
