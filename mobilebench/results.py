"""Check coverage and expose the native score without scoring a task here."""

import json
from pathlib import Path
import runpy

from . import androidworld, mobileworld
from .plan import source


def gym_results(native, plan):
    metrics = runpy.run_path(str(source("mobilegym") / "bench_env/metrics.py"))
    repeat = plan["config"]["repeat_n"]
    expected = {
        metrics["task_trial_key"](task, trial) for task in plan["expected_tasks"] for trial in range(repeat)
    }
    metas = list(native.glob("*/meta.json"))
    if not metas:
        if any(native.glob("*/results.jsonl")):
            raise ValueError("Missing MobileGym metadata")
        return False, 0, 0, None
    (meta,) = metas
    settings = json.loads(meta.read_text())
    fixed = dict(
        agent="http_agent",
        device="sim",
        eval_mode="grounded",
        judge_mode="auto",
        isolation="pages",
        model_name=plan["agent_name"],
        coord_space="norm_0_1000",
        task_instructions=None,
        task_id=None,
        task_ids=plan["tasks"] or None,
        max_steps_explicit=False,
        loop_detect=0,
    )
    for key, value in (fixed | plan["config"]).items():
        if settings.get(key if key != "browsers" else "num_browsers") != value:
            raise ValueError(f"MobileGym meta.json changed: {key}")
    rows = metrics["load_jsonl"](meta.with_name("results.jsonl"))
    keys = {metrics["result_key"](row) for row in rows}
    if not keys <= expected or len(keys) != len(rows):
        raise ValueError("Unexpected or duplicated MobileGym results")
    summary = meta.with_name("summary.json")
    if keys != expected or not summary.exists():
        return False, len(rows), sum(metrics["result_is_error"](r) for r in rows), None
    report = json.loads(summary.read_text())
    check = metrics["summarize_recorded_results"](rows, repeat_n=repeat)
    for key in ("total_episodes", "success", "failed", "error", "success_rate"):
        if report[key] != check[key]:
            raise ValueError(f"Inconsistent native MobileGym summary: {key}")
    return True, len(rows), report["error"], report["success_rate"]


def read(plan):
    native = Path(plan["run"]) / "native"
    bench = plan["benchmark"]
    if bench == "mobilegym":
        complete, count, error, rate = gym_results(native, plan)
    else:
        result = (androidworld if bench == "androidworld" else mobileworld).read_native(native)
        expected = set(plan["expected_tasks"])
        if not result["scores"].keys() <= expected:
            raise ValueError("Unexpected task in native results")
        count = len(result["scores"])
        rate, error = result["success_rate"], len(result["errors"])
        complete = count == len(expected) and not error
        if rate is None and (bench == "androidworld" or not plan["tasks"]):
            complete = False
    return dict(
        benchmark=bench,
        expected_episodes=plan["expected_episodes"],
        episodes=count,
        error=error,
        success_rate=rate if complete else None,
        complete=complete,
    )


def completed(plan):
    run = Path(plan["run"])
    if not plan["resume"]:
        if any((run / name).exists() for name in ("run.json", "native", "summary.json", "observed.json")):
            raise ValueError("Output already contains evaluation data. Use --resume with the same settings.")
        return False
    saved = json.loads((run / "run.json").read_text())
    for key in (
        "benchmark",
        "config",
        "agent_revision",
        "agent_name",
        "upstream",
        "tasks",
        "expected_tasks",
        "expected_episodes",
    ):
        if saved[key] != plan[key]:
            raise ValueError(f"Resume mismatch: {key}")
    if (
        plan["benchmark"] == "mobileworld"
        and saved["local"]["mobileworld_image"] != plan["local"]["mobileworld_image"]
    ):
        raise ValueError("Resume mismatch: MobileWorld image")
    summary = run / "summary.json"
    current = read(plan)
    if summary.exists() and json.loads(summary.read_text()).get("complete"):
        if current != json.loads(summary.read_text()):
            raise ValueError("Completed result changed or is incomplete")
        return True
    if not plan["agent_revision"] and plan["agent_url"] != saved["agent_url"]:
        raise ValueError("Resume mismatch: agent_url changed without a policy revision")
    return False
