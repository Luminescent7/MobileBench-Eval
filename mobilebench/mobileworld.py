"""Use MobileWorld's env and eval commands, including the file-based agent loader."""

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import uuid


_MW = str(Path(sys.executable).with_name("mw"))


def _scores(native):
    scores = {}
    for result in native.glob("*/result.txt"):
        name = result.parent.name
        if "_backup_" in name:  # TrajLogger preserves previous attempts here.
            continue
        try:
            first, _, reason = result.read_text().partition("\n")
            if not first.startswith("score: ") or not reason.startswith("reason: "):
                raise ValueError
            score = float(first.removeprefix("score: "))
            entries = json.loads(result.with_name("traj.json").read_text())["0"]["traj"]
            if not 0 <= score <= 1 or not isinstance(entries, list) or not entries:
                raise ValueError
            if any(row["step"] != index for index, row in enumerate(entries, 1)):
                raise ValueError
        except (OSError, KeyError, ValueError, TypeError) as exc:
            raise ValueError(f"Invalid MobileWorld result or trajectory for {name}") from exc
        scores[name] = score
    return scores


def read_native(native: Path):
    scores = _scores(native)
    result = dict(scores=scores, success_rate=None, errors=[])
    report_path = max(native.glob("eval_report_*.json"), default=None)
    if report_path is None:
        return result  # mw only produces a summary for --task ALL.
    report = json.loads(report_path.read_text())
    rows = report["tasks_with_results"]
    missing = report["tasks_with_no_results"]
    summary = report["summary"]
    successful = sum(score > 0.99 for score in scores.values())
    if (
        not scores
        or len(rows) != len(scores)
        or {row["task_name"]: row["score"] for row in rows} != scores
        or set(missing).intersection(scores)
        or len(set(missing)) != len(missing)
        or summary["total_tasks_assigned"] != len(scores) + len(missing)
        or summary["total_tasks_with_results"] != len(scores)
        or summary["total_tasks_with_no_results"] != len(missing)
        or summary["successful_tasks"] != successful
        or summary["overall_success_rate"] != successful / len(scores)
    ):
        raise ValueError("MobileWorld report does not match the native results")
    result["success_rate"] = summary["overall_success_rate"]
    result["errors"] = [f"MobileWorld result missing for {name}" for name in missing]
    return result


# load_agent_from_file imports this file under its stem and discovers exactly
# one BaseAgent subclass. Keep host-side result reading free of SDK imports.
if __name__ == Path(__file__).stem:
    import mobile_world.agents.base as agents
    from mobile_world.runtime.utils.models import JSONAction
    from mobilebench.actions import native_action
    from mobilebench.client import AgentClient

    class HttpAgent(agents.MCPAgent):
        def __init__(self, *, env, **kwargs):
            super().__init__(tools=env.tools, **kwargs)
            self.env = env
            self.client = AgentClient()

        def initialize_hook(self, instruction):
            allow_user = False
            if os.environ.get("MOBILEBENCH_USER_INTERACTION") == "1":
                metadata = self.env.get_task_metadata(task_type=self.env._current_task_type)
                allow_user = "agent-user-interaction" in metadata["tags"]
            self.client.reset(
                instruction,
                max_steps=int(os.environ["MOBILEBENCH_MAX_ROUND"]),
                tools=self.env.tools,
                allow_user_interaction=allow_user,
            )

        def predict(self, observation):
            screenshot = observation["screenshot"]
            feedback = {
                key: observation[key]
                for key in ("tool_call", "ask_user_response")
                if observation.get(key) is not None
            }
            try:
                decision = self.client.act(screenshot, feedback=feedback)
                action = native_action("mobileworld", decision, screenshot.size)
                return json.dumps(decision, ensure_ascii=False), JSONAction(**action)
            except Exception:
                self.reset()
                raise

        def reset(self):
            self.client.close()


def _credentials(plan):
    keys = []
    if plan["config"]["enable_mcp"]:
        keys.extend(["DASHSCOPE_API_KEY", "MODELSCOPE_API_KEY"])
    if plan["config"]["enable_user_interaction"]:
        keys.extend(["USER_AGENT_API_KEY", "USER_AGENT_BASE_URL", "USER_AGENT_MODEL"])
    values = {}
    if keys and (filename := plan["local"].get("mobileworld_env_file")):
        from dotenv import dotenv_values

        values = dotenv_values(filename, interpolate=False)
    values.update(os.environ)
    missing = [
        key
        for key in keys
        if not (values.get(key) or "").strip()
        or values[key].startswith(("your_", "dashscope_api_key_for_", "modelscope_api_key_for_"))
    ]
    if missing:
        raise ValueError("MobileWorld requires " + ", ".join(missing))
    return {key: values[key] for key in keys}


def _inspect(name):
    proc = subprocess.run(["docker", "container", "inspect", name], capture_output=True, text=True)
    return json.loads(proc.stdout)[0] if proc.returncode == 0 else None


@contextmanager
def _container(plan):
    source = (Path(plan["root"]) / "upstream/MobileWorld/src").resolve()
    # mw prefers a working-directory .env over an explicit --env-file.
    if Path.cwd() != source.parent or Path(".env").exists():
        raise RuntimeError("Run mw from the pinned MobileWorld checkout without a local .env")
    credentials = _credentials(plan)
    # The host-side MCP client reads these credentials at module import.
    os.environ.update(credentials)
    prefix = f"mobilebench_{uuid.uuid4().hex}"
    name = prefix + "_0"
    info = None
    with tempfile.TemporaryDirectory() as directory:
        # mw publishes the emulator/ADB ports on all interfaces by default.
        (Path(directory) / "docker").symlink_to(
            Path(__file__).resolve().parents[1] / "scripts/docker_local.py"
        )
        launch_env = dict(
            os.environ,
            PATH=directory + os.pathsep + os.environ["PATH"],
            MOBILEBENCH_DOCKER=plan["local"].get("docker", "/usr/bin/docker"),
        )
        env_file = Path(directory) / ".env"
        env_file.touch(mode=0o600)
        env_file.write_text(
            "".join(f"{k}={json.dumps(v, ensure_ascii=False)}\n" for k, v in credentials.items())
        )
        try:
            subprocess.run(
                [
                    _MW,
                    "env",
                    "run",
                    "--count",
                    "1",
                    "--prefix",
                    prefix,
                    "--mount-src",
                    "--image",
                    plan["local"]["mobileworld_image"],
                    "--env-file",
                    str(env_file),
                ],
                check=True,
                env=launch_env,
            )
            info = _inspect(name)
            if info is None:
                raise RuntimeError(f"mw env run did not launch {name}")
            mounts = {item["Destination"]: item["Source"] for item in info["Mounts"]}
            if mounts.get("/app/service/src") != str(source):
                raise RuntimeError("MobileWorld container does not use the pinned source")
            if "run" in plan:
                image_file = Path(plan["run"]) / "mobileworld-image.txt"
                digest = info["Image"]
                if image_file.exists() and image_file.read_text().strip() != digest:
                    raise ValueError("MobileWorld image ID changed since the start of this run")
                if not image_file.exists():
                    image_file.write_text(digest + "\n")
            ports = info["NetworkSettings"]["Ports"]
            if any(item["HostIp"] != "127.0.0.1" for mappings in ports.values() for item in mappings or []):
                raise RuntimeError("MobileWorld port bound outside loopback")
            port = ports["6800/tcp"][0]["HostPort"]
            yield f"http://127.0.0.1:{int(port)}"
        finally:
            info = info or _inspect(name)
            if info:
                subprocess.run(["docker", "rm", "-f", info["Id"]], check=True)


def _eval_command(plan, url):
    config = plan["config"]
    return [
        _MW,
        "eval",
        "--agent_type",
        str(Path(__file__).resolve()),
        "--aw-host",
        url,
        "--model_name",
        plan["agent_name"],
        "--max_round",
        str(config["max_round"]),
        "--step_wait_time",
        str(config["step_wait_time"]),
        "--max-concurrency",
        str(config["max_concurrency"]),
        "--task",
        ",".join(plan["tasks"]) or "ALL",
        "--log_file_root",
        str(Path(plan["run"]) / "native"),
        *(["--enable_mcp"] if config["enable_mcp"] else []),
        *(["--enable_user_interaction"] if config["enable_user_interaction"] else []),
    ]


def _terminate(signum, frame):
    raise SystemExit(128 + signum)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("plan", type=Path)
    plan = json.loads(parser.parse_args().plan.read_text())
    config = plan["config"]
    native = Path(plan["run"]) / "native"
    if plan["resume"]:
        _scores(native)  # mw skips tasks based solely on result.txt existence.
    signal.signal(signal.SIGTERM, _terminate)
    if docker := plan["local"].get("docker"):
        os.environ["PATH"] = str(Path(docker).parent) + os.pathsep + os.environ["PATH"]
    with _container(plan) as url:
        from mobile_world.runtime.client import AndroidEnvClient

        client = AndroidEnvClient(url)
        client.switch_suite_family("mobile_world")
        eligible = client.get_suite_task_list(
            enable_mcp=config["enable_mcp"], enable_user_interaction=config["enable_user_interaction"]
        )
        selected = plan["tasks"] or eligible
        if set(selected) - set(eligible) or sorted(selected) != sorted(plan["expected_tasks"]):
            raise ValueError("Unexpected MobileWorld task list for the selected track")
        subprocess.run(
            _eval_command(plan, url),
            check=True,
            env={
                **os.environ,
                "MOBILEBENCH_MAX_ROUND": str(config["max_round"]),
                "MOBILEBENCH_USER_INTERACTION": str(int(config["enable_user_interaction"])),
            },
        )
        if not plan["tasks"] and read_native(native)["success_rate"] is None:
            raise ValueError("MobileWorld ALL did not produce an official evaluation report")


if __name__ == "__main__":
    main()
