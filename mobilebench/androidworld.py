"""Launch the dedicated AVD and plug an HTTP agent into AndroidWorld's suite."""

import argparse
from contextlib import closing, contextmanager
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import time
from urllib import request, response


_FORWARDER_URL = "https://storage.googleapis.com/android_env-tasks/2024.05.13-accessibility_forwarder.apk"
_FORWARDER_SHA256 = "97a56a544e44d79f9b3181fc7dbdd72cffa908efd3d53c82afad1773061a350a"


def _cached_forwarder(home):
    """AndroidEnv 1.2.3 requests the same APK on every launch, even on an initialized AVD."""
    apk = home / _FORWARDER_URL.rsplit("/", 1)[1]
    if not apk.is_file():
        return None
    data = apk.read_bytes()
    if hashlib.sha256(data).hexdigest() != _FORWARDER_SHA256:
        raise ValueError(f"Cached APK failed SHA-256 verification: {apk}")

    class ForwarderCache(request.BaseHandler):
        def default_open(self, req):
            if req.get_method() == "GET" and req.full_url == _FORWARDER_URL:
                reply = response.addinfourl(BytesIO(data), {}, _FORWARDER_URL, 200)
                reply.msg = "OK"
                return reply

    return ForwarderCache()


def _digests(native):
    hashes = {}
    for path in (native / "checkpoints").glob("*.pkl.gz"):
        with path.open("rb") as handle:
            hashes[path.name] = hashlib.file_digest(handle, "sha256").hexdigest()
    return hashes


def read_native(native: Path):
    """Only the AndroidWorld environment unpickles its trusted checkpoints."""
    path = native.parent / "observed.json"
    hashes = _digests(native)
    if not path.exists() and not hashes:
        return {"scores": {}, "success_rate": None, "errors": []}
    observation = json.loads(path.read_text())
    if observation.pop("checkpoints") != hashes:
        raise ValueError("AndroidWorld checkpoints changed since native aggregation")
    return observation


def _observe(native, reader, process_episodes):
    fields = ["task_template", "instance_id", "is_successful", "episode_length", "run_time", "exception_info"]
    episodes = reader.load(fields=fields)
    hashes = _digests(native)
    # load() silently skips unreadable files. Never count those as completed.
    names = [row["task_template"] for row in episodes]
    if (
        len(set(names)) != len(names)
        or any(row["instance_id"] != 0 for row in episodes)
        or {f"{name}_0.pkl.gz" for name in names} != hashes.keys()
    ):
        raise ValueError("Missing, duplicate or malformed AndroidWorld checkpoint")
    scores, errors = {}, []
    for row in episodes:
        name = row["task_template"]
        if row["exception_info"] is not None:
            errors.append(f"AndroidWorld exception in {name}")
            continue
        score = float(row["is_successful"])
        if not 0 <= score <= 1:
            raise ValueError(f"Invalid AndroidWorld reward for {name}")
        scores[name] = score
    rate = float(process_episodes(episodes)["mean_success_rate"].mean()) if scores else None
    path = native.parent / "observed.json"
    temp = path.with_suffix(".tmp")
    temp.write_text(
        json.dumps(dict(scores=scores, success_rate=rate, errors=errors, checkpoints=hashes), allow_nan=False)
    )
    temp.replace(path)


def _make_agent(env, name):
    from PIL import Image
    from android_world.agents import base_agent
    from android_world.env.json_action import JSONAction
    from mobilebench.actions import native_action
    from mobilebench.client import AgentClient

    class HttpAgent(base_agent.EnvironmentInteractingAgent):
        client = None

        def close(self):
            if self.client is not None:
                self.client.close()
                self.client = None

        def reset(self, go_home=False):
            self.close()
            self.answered = False
            super().reset(go_home=go_home)
            self.env.hide_automation_ui()

        def step(self, goal):
            # AndroidWorld records an answer in the interaction cache. Its
            # separate terminal status consumes the following agent step.
            if self.answered:
                action = {"action_type": "status", "goal_status": "complete"}
                pixels = None
            else:
                if self.client is None:
                    self.client = AgentClient()
                    self.client.reset(goal, max_steps=self._max_steps)
                pixels = self.get_post_transition_state().pixels
                decision = self.client.act(Image.fromarray(pixels))
                action = native_action("androidworld", decision, self.env.logical_screen_size)
            done = action["action_type"] == "status"
            if not done:
                self.env.execute_action(JSONAction(**action))
                self.answered = action["action_type"] == "answer"
            return base_agent.AgentInteractionResult(done, {"action": action, "raw_screenshot": pixels})

    return HttpAgent(env, name=name, transition_pause=None)


def require_avd(local, setup=False):
    """An interrupted installation can leave a valid .ini without any benchmark apps."""
    home, name = Path(local["avd_home"]), local["avd"]
    if not (home / f"{name}.ini").is_file():
        raise FileNotFoundError(f"Missing AVD {name} in {home}. Run bash scripts/setup_androidworld.sh")
    if not setup and (home / f"{name}.mobilebench-pending").exists():
        raise RuntimeError(
            "AndroidWorld initialization is incomplete. Resume with bash scripts/setup_androidworld.sh"
        )


def _sync_snapshots(controller, files, native, packages, *, setup):
    """Preserve the official app snapshots that API 33 can remove on cold boot."""
    backup = "/data/local/mobilebench/snapshots"

    def verify(path):
        missing = [pkg for pkg in packages if not files.check_directory_exists(f"{path}/{pkg}", controller)]
        if missing:
            raise RuntimeError(f"Missing AndroidWorld snapshots in {path}: {missing}. Reinitialize the AVD.")

    if setup:
        verify(native)
        files.clear_directory(backup, controller)
        files.copy_dir(native, backup, controller)
        verify(backup)
    else:
        if not files.check_directory_exists(native, controller):
            verify(backup)
            files.copy_dir(backup, native, controller)
        verify(native)


def _check_ports(*ports):
    for port in ports:
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", port))
                sock.listen()
            except OSError as exc:
                raise RuntimeError(f"AndroidWorld requires a free local port {port}") from exc


@contextmanager
def _emulator(plan):
    local = plan["local"]
    console, grpc = int(local.get("console_port", 5554)), int(local.get("grpc_port", 8554))
    _check_ports(console, console + 1, grpc)
    adb = local["adb"]
    home = local.get("avd_home") or str(Path(plan["root"]) / "cache/androidworld")
    cmd = [
        local["emulator"],
        "-avd",
        local.get("avd", "AndroidWorldAvd"),
        "-no-window",
        "-no-audio",
        "-no-snapshot",
        "-no-metrics",
        "-port",
        str(console),
        "-grpc",
        str(grpc),
        # A bare -grpc listens on every interface. Keep the SDK's local
        # endpoint and permit only the four RPCs used by AndroidEnv.
        "-grpc-use-jwt",
        "-grpc-allowlist",
        str(Path(__file__).resolve().parents[1] / "configs/androidworld-grpc.json"),
    ]
    # The emulator treats http_proxy as a proxy for all guest TCP traffic,
    # including AndroidEnv's accessibility connection back to 10.0.2.2.
    env = {k: v for k, v in os.environ.items() if k.lower() != "http_proxy"}
    process = subprocess.Popen(cmd, env={**env, "ANDROID_AVD_HOME": home})
    try:
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError("AndroidWorld emulator exited during startup")
            result = subprocess.run(
                [adb, "-s", f"emulator-{console}", "shell", "getprop", "sys.boot_completed"],
                timeout=30,
                text=True,
                capture_output=True,
            )
            if result.returncode == 0 and result.stdout.strip() == "1" and process.poll() is None:
                yield dict(console_port=console, grpc_port=grpc, adb_path=adb)
                return
            time.sleep(2)
        raise TimeoutError("AndroidWorld emulator failed to boot within 300 seconds")
    finally:
        if process.poll() is None:
            process.terminate()
        try:
            process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def _evaluate(plan, env):
    from android_world import checkpointer, registry, suite_utils

    config = plan["config"]
    family = config["suite_family"]
    suite = suite_utils.create_suite(
        registry.TaskRegistry().get_registry(family=family),
        n_task_combinations=config["n_task_combinations"],
        seed=config["task_random_seed"],
        tasks=plan["tasks"] or None,
        use_identical_params=False,
    )
    suite.suite_family = family
    if sorted(suite) != sorted(plan["expected_tasks"]):
        raise ValueError("Unexpected AndroidWorld task list")
    native = Path(plan["run"]) / "native"
    if plan["resume"]:
        read_native(native)
    reader = checkpointer.IncrementalCheckpointer(str(native / "checkpoints"))
    with closing(_make_agent(env, plan["agent_name"])) as agent:
        try:
            suite_utils.run(suite, agent, checkpointer=reader, demo_mode=False)
        finally:
            _observe(native, reader, suite_utils.process_episodes)


def _terminate(signum, frame):
    raise SystemExit(128 + signum)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("plan", type=Path)
    parser.add_argument("--setup", action="store_true")
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text())
    from android_world.env import adb_utils, device_constants, env_launcher
    from android_world.env.setup_device import setup
    from android_world.utils import file_utils

    signal.signal(signal.SIGTERM, _terminate)
    # Only this benchmark's dedicated worker uses the optional local download.
    cache = _cached_forwarder(Path(plan["local"]["avd_home"]))
    if cache is not None:
        request.install_opener(request.build_opener(cache))
    with _emulator(plan) as options:
        with closing(env_launcher.load_and_setup_env(emulator_setup=args.setup, **options)) as env:
            packages = [app.package_name() for app in setup._APPS]
            _sync_snapshots(
                env.controller, file_utils, device_constants.SNAPSHOT_DATA, packages, setup=args.setup
            )
            if args.setup:
                # Flush Android's delayed app permission updates and the new
                # snapshot files before shutting down the dedicated emulator.
                adb_utils.check_ok(
                    adb_utils.issue_generic_request(
                        ["shell", "cmd", "appops", "write-settings"], env.controller
                    )
                )
                adb_utils.check_ok(adb_utils.issue_generic_request(["shell", "sync"], env.controller))
            else:
                _evaluate(plan, env)


if __name__ == "__main__":
    main()
