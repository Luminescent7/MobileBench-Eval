#!/usr/bin/env python3
"""Run an official mobile benchmark with an external HTTP policy."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile

if __name__ == "__main__":
    launcher = Path(__file__).resolve().parent / ".envs/launcher/bin/python"
    if launcher.is_file() and Path(sys.prefix) != launcher.parent.parent:
        os.execv(launcher, [str(launcher), "-B", *sys.argv])

from mobilebench import plan as plans, results
from mobilebench.client import request


def parse():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("benchmark", choices=plans.PROJECTS)
    p.add_argument("--agent-url", default="http://127.0.0.1:8000")
    p.add_argument("--agent-name", default="http_agent")
    p.add_argument("--agent-revision", default="")
    p.add_argument("--task", action="append", default=[], help="Official task ID. Repeat for multiple tasks.")
    p.add_argument("--output", type=Path)
    p.add_argument("--resume", type=Path, metavar="RUN_DIR")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--setup", action="store_true", help="Initialize a newly created AndroidWorld AVD")
    gym = p.add_argument_group("MobileGym")
    gym.add_argument("--split")
    for key in ("parallel", "processes", "browsers", "sample-seed", "sample-n", "repeat-n"):
        gym.add_argument("--" + key, type=int)
    world = p.add_argument_group("MobileWorld")
    for key in ("enable_mcp", "enable_user_interaction"):
        world.add_argument("--" + key, "--" + key.replace("_", "-"), action="store_true", default=None)
    args = p.parse_args()
    if args.setup and (args.benchmark != "androidworld" or args.resume):
        p.error("--setup is only valid for AndroidWorld initialization")
    return args


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
    tmp.replace(path)


def execute(args, plan):
    from mobilebench.runtime import launch

    run = Path(plan["run"])
    if args.setup:
        with tempfile.TemporaryDirectory() as temp:
            manifest = Path(temp) / "setup.json"
            save(manifest, plan)
            launch(plan, manifest, setup=True)
        return
    if results.completed(plan):
        print(f"Already complete: {run}")
        return
    if not request(plan["agent_url"], "/health", timeout=10).get("ok"):
        raise RuntimeError("Policy did not report ok=true")
    (run / "native").mkdir(parents=True, exist_ok=args.resume is not None)
    save(run / "run.json", plan)
    print(f"Run directory: {run}", flush=True)
    launch(plan, run / "run.json")
    summary = results.read(plan)
    save(run / "summary.json", summary)
    print(json.dumps(summary))
    if not summary["complete"]:
        raise RuntimeError("Incomplete native results, see console.log")


def main():
    args = parse()
    plan = plans.build(args)
    if args.dry_run:
        print(json.dumps(dict(plan, completed=results.completed(plan)), ensure_ascii=False, indent=2))
        return

    def terminate(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, terminate)
    cache = plans.ROOT / "cache"
    cache.mkdir(exist_ok=True)
    with (cache / f"{args.benchmark}.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError(f"{args.benchmark} already running in this checkout") from None
        execute(args, plan)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
    except (ValueError, RuntimeError, OSError, subprocess.CalledProcessError, KeyError) as exc:
        sys.exit(f"Evaluation failed: {exc}")
