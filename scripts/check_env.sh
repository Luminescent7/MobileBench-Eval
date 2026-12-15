#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
exec .envs/launcher/bin/python -B - "${1:-all}" <<'PY'
import json
import os
from pathlib import Path
import subprocess
import sys

from mobilebench.plan import ROOT, PROJECTS, environment, source

target = sys.argv[1]
if target not in ("all", *PROJECTS):
    sys.exit("Usage: bash scripts/check_env.sh [all|androidworld|mobileworld|mobilegym]")


def require(path, executable=False):
    if not Path(path).exists() or executable and not os.access(path, os.X_OK):
        raise FileNotFoundError(path)


def check(bench):
    plan = json.loads(subprocess.check_output([sys.executable, "evaluate.py", bench, "--dry-run"]))
    local = plan["local"]
    env = environment(plan)
    python = ROOT/".envs"/bench/"bin/python"
    require(python, True)
    cwd = ROOT if bench == "androidworld" else source(bench)
    def probe(code):
        subprocess.run([python, "-B", "-c", code], env=env, cwd=cwd, check=True)
    if bench == "androidworld":
        from mobilebench.androidworld import _cached_forwarder, require_avd
        probe("from android_world import registry, suite_utils; from android_world.env import env_launcher")
        if (python.parents[1]/"upstream.sha").read_text().strip() != plan["upstream"]:
            raise RuntimeError("Wrong AndroidWorld wheel revision")
        require(local["adb"], True)
        require(local["emulator"], True)
        require_avd(local)
        _cached_forwarder(Path(local["avd_home"]))
    if bench == "mobileworld":
        probe("from mobile_world.runtime.client import AndroidEnvClient")
        require(python.with_name("mw"), True)
        subprocess.run([local["docker"], "image", "inspect", local["mobileworld_image"],
                        "--format", "{{.Id}}"], check=True)
    if bench in ("androidworld", "mobileworld") and not os.access("/dev/kvm", os.R_OK | os.W_OK):
        raise RuntimeError("KVM unavailable or insufficient permissions")
    if bench == "mobilegym":
        probe("from playwright.sync_api import sync_playwright; import runpy; "
              "runpy.run_path('scripts/server/api_gateway.py'); "
              "p=sync_playwright().start(); browser=p.chromium.launch(headless=True); browser.close(); p.stop()")
        for item in ("mobilegym-data/NOTICE", "dist/index.html", "node_modules/.bin/vite"):
            require(cwd/item)
        if (cwd/"dist/.upstream-sha").read_text().strip() != plan["upstream"]:
            raise RuntimeError("Wrong MobileGym frontend revision")
        subprocess.run([local["nginx"], "-v"], check=True)
    print(f"OK {bench} {plan['upstream'][:12]} {plan['expected_episodes']} episodes", flush=True)


failed = False
for bench in PROJECTS if target == "all" else [target]:
    try:
        check(bench)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"FAIL {bench} {exc}", file=sys.stderr)
        failed = True
sys.exit(int(failed))
PY
