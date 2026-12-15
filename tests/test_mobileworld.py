import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from mobilebench import mobileworld as mw


def _task(native, name, score):
    task = native / name
    task.mkdir(parents=True)
    (task / "result.txt").write_text(f"score: {score}\nreason: native")
    (task / "traj.json").write_text('{"0": {"traj": [{"step": 1}]}}')


def test_subset_has_no_synthetic_rate_and_requires_a_trajectory(tmp_path):
    _task(tmp_path, "A", 0.8)
    assert mw.read_native(tmp_path) == {"scores": {"A": 0.8}, "success_rate": None, "errors": []}
    (tmp_path / "A" / "traj.json").write_text("{}")
    with pytest.raises(ValueError, match="A"):
        mw.read_native(tmp_path)


def test_all_report_must_match_scores_and_strict_threshold(tmp_path):
    _task(tmp_path, "A", 0.99)
    _task(tmp_path, "B", 1.0)
    path = tmp_path / "eval_report_20261010_120000.json"
    report = {
        "summary": {
            "total_tasks_assigned": 2,
            "total_tasks_with_results": 2,
            "successful_tasks": 1,
            "total_tasks_with_no_results": 0,
            "overall_success_rate": 0.5,
        },
        "tasks_with_results": [{"task_name": "A", "score": 0.99}, {"task_name": "B", "score": 1}],
        "tasks_with_no_results": [],
    }
    path.write_text(json.dumps(report))
    assert mw.read_native(tmp_path)["success_rate"] == 0.5
    report["summary"]["overall_success_rate"] = 1.0
    path.write_text(json.dumps(report))
    with pytest.raises(ValueError, match="report"):
        mw.read_native(tmp_path)


def test_eval_invokes_upstream_with_file_agent_and_explicit_track(tmp_path):
    plan = {
        "run": str(tmp_path),
        "agent_name": "test",
        "tasks": [],
        "config": dict(
            max_round=50, step_wait_time=3, max_concurrency=1, enable_mcp=True, enable_user_interaction=False
        ),
    }
    cmd = mw._eval_command(plan, "http://localhost:6800")
    assert Path(cmd[0]).name == "mw" and cmd[1] == "eval"
    assert cmd[cmd.index("--task") + 1] == "ALL"
    assert cmd[cmd.index("--agent_type") + 1] == str(Path(mw.__file__).resolve())
    assert "--enable_mcp" in cmd and "--enable_user_interaction" not in cmd
    assert cmd[cmd.index("--log_file_root") + 1] == str(tmp_path / "native")


def test_container_is_source_mounted_and_removed_by_id_after_failure(tmp_path, monkeypatch):
    src = tmp_path / "upstream" / "MobileWorld" / "src"
    src.mkdir(parents=True)
    monkeypatch.chdir(src.parent)
    run = Mock()
    monkeypatch.setattr(mw.subprocess, "run", run)
    info = {
        "Id": "owned-id",
        "Image": "sha256:one",
        "Mounts": [{"Source": str(src), "Destination": "/app/service/src"}],
        "NetworkSettings": {"Ports": {"6800/tcp": [{"HostIp": "127.0.0.1", "HostPort": "6888"}]}},
    }
    monkeypatch.setattr(mw, "_inspect", lambda name: info)
    plan = {
        "root": str(tmp_path),
        "local": {"mobileworld_image": "pinned"},
        "config": {"enable_mcp": False, "enable_user_interaction": False},
    }
    plan["run"] = str(tmp_path)
    with pytest.raises(RuntimeError, match="sample"):
        with mw._container(plan) as url:
            assert url == "http://127.0.0.1:6888"
            launch = run.call_args.args[0]
            assert "--mount-src" in launch and "--prefix" in launch
            env_file = Path(launch[launch.index("--env-file") + 1])
            assert env_file.read_text() == ""
            raise RuntimeError("sample")
    assert not env_file.exists()
    info["Image"] = "sha256:other"
    with pytest.raises(ValueError, match="image ID"):
        with mw._container(plan):
            pytest.fail("Cannot mix two Docker images during a run")
    assert run.call_args.args[0] == ["docker", "rm", "-f", "owned-id"]


def test_track_credentials_are_private(monkeypatch):
    plan = {"config": {"enable_mcp": True, "enable_user_interaction": False}, "local": {}}
    monkeypatch.setenv("API_KEY", "unrelated")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "testing-only")
    monkeypatch.setenv("USER_AGENT_API_KEY", "inactive")
    monkeypatch.delenv("MODELSCOPE_API_KEY", raising=False)
    with pytest.raises(ValueError, match="MODELSCOPE_API_KEY") as exc:
        mw._credentials(plan)
    assert "testing-only" not in str(exc.value)
    monkeypatch.setenv("MODELSCOPE_API_KEY", "test-tool")
    assert mw._credentials(plan) == {"DASHSCOPE_API_KEY": "testing-only", "MODELSCOPE_API_KEY": "test-tool"}


def test_container_must_use_pinned_source(tmp_path, monkeypatch):
    src = tmp_path / "upstream" / "MobileWorld" / "src"
    src.mkdir(parents=True)
    monkeypatch.chdir(src.parent)
    monkeypatch.setattr(mw.subprocess, "run", Mock())
    monkeypatch.setattr(mw, "_inspect", lambda name: {"Id": "owned-id", "Mounts": []})
    plan = {
        "root": str(tmp_path),
        "local": {"mobileworld_image": "pinned"},
        "config": {"enable_mcp": False, "enable_user_interaction": False},
    }
    with pytest.raises(RuntimeError, match="source"):
        with mw._container(plan):
            pytest.fail("An unmounted source tree should not reach mw eval")
    assert mw.subprocess.run.call_args.args[0] == ["docker", "rm", "-f", "owned-id"]


def test_only_container_publication_address_changes():
    from scripts.docker_local import local_ports

    assert local_ports(["run", "--privileged", "-p", "6800:6800", "-p", "5557:5556", "image"]) == [
        "run",
        "--privileged",
        "-p",
        "127.0.0.1:6800:6800",
        "-p",
        "127.0.0.1:5557:5556",
        "image",
    ]
    assert local_ports(["ps", "-a"]) == ["ps", "-a"]
