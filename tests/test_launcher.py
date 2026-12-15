import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def cli(*args, ok=True):
    p = subprocess.run(
        [sys.executable, str(ROOT / "evaluate.py"), *args, "--dry-run"], text=True, capture_output=True
    )
    assert (p.returncode == 0) == ok, p.stderr
    if ok:
        return json.loads(p.stdout)


@pytest.mark.parametrize(
    "bench,flags,count",
    [
        ("androidworld", [], 116),
        ("mobileworld", [], 117),
        ("mobileworld", ["--enable_mcp", "--enable_user_interaction"], 201),
        ("mobilegym", [], 256),
    ],
)
def test_native_inventory(bench, flags, count, tmp_path):
    plan = cli(bench, *flags, "--output", str(tmp_path / "unused"))
    assert len(plan["expected_tasks"]) == plan["expected_episodes"] == count
    assert not plan["completed"] and not (tmp_path / "unused").exists()


def test_no_silent_reductions():
    cli("mobilegym", "--task", "not.found", ok=False)
    cli("androidworld", "--parallel", "1", ok=False)
    cli("mobileworld", "--task", "ChangeWallpaperTask", "--task", "ChangeWallpaperTask", ok=False)
    plan = cli("mobilegym", "--task", "clock.ToggleAlarm", "--repeat-n", "2")
    assert plan["expected_episodes"] == 2


def test_resume_rechecks_policy_and_raw_results(tmp_path):
    from mobilebench.results import completed, read

    plan = cli("mobilegym", "--parallel", "1", "--task", "clock.ToggleAlarm", "--output", str(tmp_path))
    native = tmp_path / "native" / "demo"
    native.mkdir(parents=True)
    plan["resume"] = True
    (tmp_path / "run.json").write_text(json.dumps(plan))
    with pytest.raises(ValueError, match="agent_url"):
        completed(dict(plan, agent_url="http://example.org"))
    meta = dict(
        plan["config"],
        num_browsers=1,
        agent="http_agent",
        device="sim",
        eval_mode="grounded",
        judge_mode="auto",
        max_steps_explicit=False,
        loop_detect=0,
        isolation="pages",
        model_name=plan["agent_name"],
        coord_space="norm_0_1000",
        task_ids=plan["tasks"],
    )

    def publish(settings):
        (native / "meta.json").write_text(json.dumps(settings))

    publish(dict(meta, eval_mode="text"))
    with pytest.raises(ValueError, match="eval_mode"):
        completed(plan)
    publish(meta)
    assert not completed(plan)
    row = json.dumps(dict(id="clock.ToggleAlarm", trial_id=0, is_success=True)) + "\n"
    (native / "results.jsonl").write_text(row * 2)
    with pytest.raises(ValueError, match="duplicated"):
        completed(plan)
    (native / "results.jsonl").write_text(row)
    (native / "summary.json").write_text(
        json.dumps(dict(total_episodes=1, success=1, failed=0, error=0, success_rate=1))
    )
    summary = read(plan)
    assert summary["complete"] and summary["success_rate"] == 1
    (tmp_path / "summary.json").write_text(json.dumps(summary))
    assert completed(plan)
    (native / "results.jsonl").write_text("")
    with pytest.raises(ValueError, match="changed"):
        completed(plan)
