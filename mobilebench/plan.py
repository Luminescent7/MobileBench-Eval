"""Resolve a fixed upstream checkout, official task inventory and run settings."""

import ast
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
from urllib.parse import urlsplit
import uuid

import yaml

ROOT = Path(__file__).resolve().parents[1]
PROJECTS = dict(androidworld="android_world", mobileworld="MobileWorld", mobilegym="mobilegym")


def source(bench):
    return ROOT / "upstream" / PROJECTS[bench]


def verify_source(bench):
    src = source(bench)

    def git(directory, *args):
        return subprocess.check_output(["git", "-C", directory, *args], text=True).strip()

    entry = git(ROOT, "ls-files", "--stage", "--", src).split()
    if len(entry) != 4 or entry[0] != "160000" or not (src / ".git").exists():
        raise ValueError(f"Initialize the pinned submodule {src} with scripts/setup.sh")
    if git(src, "rev-parse", "HEAD") != entry[1] or git(src, "status", "--porcelain"):
        raise ValueError(f"Unexpected revision or local modifications in {src}")
    return entry[1]


def local_settings():
    path = ROOT / "configs/local.yaml"
    cfg = (yaml.safe_load(path.read_text()) or {}) if path.exists() else {}

    def resolve(key, default):
        value = Path(cfg.get(key) or default).expanduser()
        return str((ROOT / value).resolve())

    sdk = resolve("sdk", "cache/sdk")
    nginx = ROOT / "cache/nginx/sbin/nginx"
    return dict(
        sdk=sdk,
        adb=resolve("adb", sdk + "/platform-tools/adb"),
        emulator=resolve("emulator", sdk + "/emulator/emulator"),
        avd=cfg.get("avd", "AndroidWorldAvd"),
        avd_home=resolve("avd_home", "cache/androidworld"),
        console_port=int(cfg.get("console_port", 5554)),
        grpc_port=int(cfg.get("grpc_port", 8554)),
        mobileworld_env_file=resolve("mobileworld_env_file", "configs/mobileworld.env"),
        mobileworld_image=cfg.get("mobileworld_image", "ghcr.io/tongyi-mai/mobile_world:latest"),
        docker=resolve("docker", shutil.which("docker") or "/usr/bin/docker"),
        nginx=resolve("nginx", nginx if nginx.exists() else shutil.which("nginx") or "/usr/sbin/nginx"),
        gym_port=int(cfg.get("gym_port", 14180)),
    )


def environment(plan):
    bench = plan["benchmark"]
    src = source(bench)
    bin_dir = ROOT / ".envs" / bench / "bin"
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("PYTHON", "MOBILEGYM", "MACU_", "CUA_", "NATIVE_MACU", "OPENAI_"))
        and k not in {"VIRTUAL_ENV", "CONDA_PREFIX"}
    }
    # Keep the host's direct download routes alongside the local policy and emulator.
    bypass = env.get("no_proxy") or env.get("NO_PROXY")
    no_proxy = "localhost,127.0.0.1" + ("," + bypass if bypass else "")
    env.update(
        PATH=f"{bin_dir}:{env['PATH']}",
        VIRTUAL_ENV=str(bin_dir.parent),
        PYTHONPATH=f"{ROOT}:{src / 'src' if bench == 'mobileworld' else src}",
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONUNBUFFERED="1",
        PLAYWRIGHT_BROWSERS_PATH=str(ROOT / "cache/playwright"),
        MOBILEBENCH_AGENT_URL=plan["agent_url"],
        MOBILEBENCH_BENCHMARK=bench,
        NO_PROXY=no_proxy,
        no_proxy=no_proxy,
    )
    if bench == "androidworld":
        env.update(
            PYTHONPATH=str(ROOT),
            ANDROID_HOME=plan["local"]["sdk"],
            ANDROID_SDK_ROOT=plan["local"]["sdk"],
            ANDROID_AVD_HOME=plan["local"]["avd_home"],
            # Upstream uses fixed temporary filenames and an APK cache below tempfile.gettempdir().
            TMPDIR=str(Path(plan["local"]["avd_home"]) / "tmp"),
        )
    return env


def world_tasks(src, config):
    # Import failures can silently reduce the runtime registry. Compare to all tracked definitions.
    for path in (src / "src/mobile_world/tasks/definitions").rglob("*.py"):
        for node in ast.parse(path.read_bytes()).body:
            if not isinstance(node, ast.ClassDef) or not any(
                isinstance(base, ast.Name) and base.id == "BaseTask" for base in node.bases
            ):
                continue
            (tags,) = [
                ast.literal_eval(field.value)
                for field in node.body
                if isinstance(field, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "task_tags" for t in field.targets)
            ]
            if "agent-mcp" in tags and not config["enable_mcp"]:
                continue
            if "agent-user-interaction" in tags and not config["enable_user_interaction"]:
                continue
            yield node.name


def inventory(plan):
    bench = plan["benchmark"]
    src, cfg, tasks = source(bench), plan["config"], plan["tasks"]
    if bench == "androidworld":
        if cfg["suite_family"] != "android_world" or cfg["n_task_combinations"] != 1:
            raise ValueError("Only the official AndroidWorld single-combination suite is supported")
        names = [r["task_name"] for r in json.loads((src / "android_world/task_metadata.json").read_text())]
    elif bench == "mobileworld":
        names = list(world_tasks(src, cfg))
    else:
        splits = runpy.run_path(str(src / "bench_env/splits.py"))
        cfg["split"] = splits["normalize_spec"](cfg["split"])
        names = splits["resolve_split"](cfg["split"])
        if not 1 <= cfg["processes"] <= cfg["browsers"] <= cfg["parallel"]:
            raise ValueError("Expected 1 <= processes <= browsers <= parallel")
        if cfg["repeat_n"] < 1 or (cfg["sample_n"] is not None and cfg["sample_n"] < 1):
            raise ValueError("Sample and repeat counts must be positive")
    if not names or len(set(names)) != len(names) or len(set(tasks)) != len(tasks):
        raise ValueError("Empty inventory or duplicate task IDs")
    if missing := set(tasks).difference(names):
        raise ValueError(f"Unavailable {bench} tasks for this track or split: {sorted(missing)}")
    selected = sorted(tasks or names)
    if bench == "mobilegym":
        # Only the native factory knows which tasks expand to multiple instances.
        python = ROOT / ".envs/mobilegym/bin/python"
        if python.exists() or cfg["sample_n"]:
            command = [python, "-B", "-m", "mobilebench.mobilegym", "--list-instances"]
            output = subprocess.check_output(
                command, cwd=src, env=environment(plan), input=json.dumps(plan), text=True
            )
            instances = json.loads(output.splitlines()[-1])
            if sorted({splits["base_task_id"](i) for i in instances}) != selected or len(
                set(instances)
            ) != len(instances):
                raise ValueError("MobileGym registry differs from the requested split")
            return sorted(instances)
    return selected


def build(args):
    bench = args.benchmark
    config = yaml.safe_load((ROOT / "configs" / f"{bench}.yaml").read_text())
    for key in (
        "split",
        "parallel",
        "processes",
        "browsers",
        "sample_seed",
        "sample_n",
        "repeat_n",
        "enable_mcp",
        "enable_user_interaction",
    ):
        value = getattr(args, key)
        if value is not None:
            if key not in config:
                raise ValueError(f"{key} is unavailable for {bench}")
            config[key] = value
    if bench == "mobilegym" and args.parallel is not None:
        if args.processes is None:
            config["processes"] = min(config["processes"], config["parallel"], args.browsers or 16)
        if args.browsers is None:
            config["browsers"] = config["processes"]
    url = urlsplit(args.agent_url)
    if (
        url.scheme not in {"http", "https"}
        or not url.hostname
        or url.username is not None
        or url.query
        or url.fragment
    ):
        raise ValueError("Use an HTTP(S) policy URL without credentials, query or fragment")
    if args.output and args.resume and args.output.resolve() != args.resume.resolve():
        raise ValueError("--output must be the original run directory when resuming")
    run = (args.resume or args.output or ROOT / "runs" / bench / uuid.uuid4().hex[:12]).resolve()
    plan = dict(
        root=str(ROOT),
        run=str(run),
        benchmark=bench,
        upstream=verify_source(bench),
        agent_url=args.agent_url,
        agent_name=args.agent_name,
        agent_revision=args.agent_revision,
        tasks=args.task,
        config=config,
        local=local_settings(),
        resume=bool(args.resume),
    )
    plan["expected_tasks"] = inventory(plan)
    plan["expected_episodes"] = len(plan["expected_tasks"]) * config.get("repeat_n", 1)
    return plan
