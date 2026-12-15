"""Convert one policy response to one native action."""

import math


def _point(point, size):
    if not isinstance(point, (list, tuple)) or len(point) != 2:
        raise ValueError("A point must have x and y coordinates")
    if any(type(v) not in (float, int) or not math.isfinite(v) or not 0 <= v <= 1000 for v in point):
        raise ValueError("Coordinates must be numbers from 0 to 1000")
    return {key: round(v * (n - 1) / 1000) for key, v, n in zip(("x", "y"), point, size, strict=True)}


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Action requires nonempty text")
    return value


def native_action(benchmark, action, size):
    """Translate one normalized policy action into one action the pinned device implements."""
    kind = action["action"]
    mobile = benchmark == "mobileworld"
    if kind in ("CLICK", "LONG_PRESS", "LONGPRESS", "DOUBLE_TAP"):
        name = "long_press" if kind == "LONGPRESS" else kind.lower()
        return {"action_type": name, **_point(action.get("point"), size)}
    if kind == "TYPE":
        if not isinstance(action.get("value"), str) or not action["value"]:
            raise ValueError("TYPE requires nonempty text")
        fields = {"action_type": "input_text", "text": action["value"]}
        if mobile and (action.get("point") is not None or action.get("clear")):
            raise ValueError("MobileWorld input_text operates on the focused field")
        if action.get("point") is not None:
            fields.update(_point(action["point"], size))
        if action.get("clear"):
            fields["clear_text"] = True
        return fields
    if kind in ("SWIPE", "DRAG"):
        start, end = (_point(action.get(key), size) for key in ("point1", "point2"))
        if kind == "DRAG" and mobile:
            return {
                "action_type": "drag",
                "start_x": start["x"],
                "start_y": start["y"],
                "end_x": end["x"],
                "end_y": end["y"],
            }
        if kind == "DRAG":
            raise ValueError("AndroidWorld has no JSONAction for drag")
        dx = (action["point2"][0] - action["point1"][0]) * (size[0] - 1)
        dy = (action["point2"][1] - action["point1"][1]) * (size[1] - 1)
        if dx == dy == 0:
            raise ValueError("A swipe needs two distinct points")
        axis = "x" if abs(dx) >= abs(dy) else "y"
        direction = ("right" if dx > 0 else "left") if axis == "x" else ("down" if dy > 0 else "up")
        if mobile:
            return {"action_type": "swipe", "direction": direction, **start}
        # Upstream scroll directions describe the page: the finger moves the opposite way.
        opposite = {"right": "left", "left": "right", "down": "up", "up": "down"}
        return {"action_type": "scroll", "direction": opposite[direction]}
    if kind == "AWAKE":
        return {"action_type": "open_app", "app_name": _text(action.get("value"))}
    if kind == "ANSWER":
        return {"action_type": "answer", "text": _text(action.get("value"))}
    if kind == "ASK_USER" and mobile:
        return {"action_type": "ask_user", "text": _text(action.get("value"))}
    if kind == "MCP" and mobile:
        arguments = action.get("action_json")
        if not isinstance(arguments, dict):
            raise ValueError("MCP action_json must be an object")
        return {
            "action_type": "mcp",
            "action_name": _text(action.get("action_name")),
            "action_json": arguments,
        }
    if kind in ("COMPLETE", "ABORT"):
        if mobile:
            return {"action_type": "finished" if kind == "COMPLETE" else "unknown"}
        return {"action_type": "status", "goal_status": "complete" if kind == "COMPLETE" else "infeasible"}
    commands = {"BACK": "navigate_back", "HOME": "navigate_home", "ENTER": "keyboard_enter", "WAIT": "wait"}
    if kind not in commands:
        raise ValueError(f"Unsupported {benchmark} action {kind!r}")
    return {"action_type": commands[kind]}


def validate_action(benchmark, action, tools=(), allow_user_interaction=False):
    if not isinstance(action, dict) or not isinstance(action.get("action"), str):
        raise ValueError("Expected a JSON object with an action name")
    action = action.copy()
    kind = action["action"]
    if kind == "LONGPRESS":
        kind = action["action"] = "LONG_PRESS"
    if kind == "TYPE" and type(action.get("clear", False)) is not bool:
        raise ValueError("clear must be a boolean")
    if benchmark == "mobilegym":
        if kind in ("MCP", "ASK_USER"):
            raise ValueError(f"Unsupported MobileGym action {kind}")
        if kind in ("SWIPE", "DRAG"):
            for key in ("point1", "point2"):
                _point(action.get(key), (1001, 1001))
        elif kind == "WAIT":
            seconds = action.setdefault("value", 1)
            if type(seconds) not in (float, int) or not math.isfinite(seconds) or seconds < 0:
                raise ValueError("WAIT requires non-negative seconds")
        elif kind not in ("RECENT", "NOOP"):
            native_action("androidworld", action, (1001, 1001))
    elif benchmark in ("androidworld", "mobileworld"):
        native_action(benchmark, action, (1001, 1001))
        if kind == "ASK_USER" and not allow_user_interaction:
            raise ValueError("User interaction unavailable for this task")
        if kind == "MCP" and action["action_name"] not in {tool["name"] for tool in tools}:
            raise ValueError("Tool unavailable for this task")
    else:
        raise ValueError(f"Unknown benchmark {benchmark}")
    return action
