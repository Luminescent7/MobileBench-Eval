"""No SDK or emulator is required for these boundary tests."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from mobilebench import androidworld as aw


def test_checkpoint_summary_uses_native_aggregation_and_checks_inputs(tmp_path):
    native = tmp_path / "native"
    directory = native / "checkpoints"
    directory.mkdir(parents=True)
    checkpoint = directory / "A_0.pkl.gz"
    checkpoint.write_bytes(b"native")
    rows = [dict(task_template="A", instance_id=0, is_successful=0.25, exception_info=None)]
    reader = Mock()
    reader.load.return_value = rows
    process = Mock(return_value={"mean_success_rate": SimpleNamespace(mean=lambda: 0.25)})
    aw._observe(native, reader, process)
    process.assert_called_once_with(rows)
    assert aw.read_native(native) == {"scores": {"A": 0.25}, "success_rate": 0.25, "errors": []}
    checkpoint.write_bytes(b"changed")
    with pytest.raises(ValueError, match="checkpoint"):
        aw.read_native(native)


def test_exception_is_not_a_zero_and_missing_checkpoint_is_detected(tmp_path):
    native = tmp_path / "native"
    directory = native / "checkpoints"
    directory.mkdir(parents=True)
    (directory / "A_0.pkl.gz").touch()
    reader = Mock()
    reader.load.return_value = [dict(task_template="A", instance_id=0, exception_info="failed")]
    aw._observe(native, reader, Mock())
    result = aw.read_native(native)
    assert not result["scores"] and result["errors"] and result["success_rate"] is None
    reader.load.return_value = []
    with pytest.raises(ValueError, match="checkpoint"):
        aw._observe(native, reader, Mock())


def test_emulator_closed_on_boot_failure(monkeypatch, tmp_path):
    emulator = Mock()
    emulator.poll.return_value = 1
    monkeypatch.setattr(aw.subprocess, "Popen", Mock(return_value=emulator))
    monkeypatch.setattr(aw, "_check_ports", Mock())
    plan = {"root": str(tmp_path), "local": {"adb": "adb", "emulator": "emulator", "avd": "Test"}}
    with pytest.raises(RuntimeError, match="emulator"):
        with aw._emulator(plan):
            pytest.fail("A dead emulator should not reach the evaluator")
    emulator.wait.assert_called_once()


def test_sdk_script_creates_missing_avd_once_and_forwards_setup(tmp_path):
    from pathlib import Path
    import shutil
    import subprocess
    import sys

    script = Path(__file__).resolve().parents[1] / "scripts/setup_androidworld.sh"
    (tmp_path / "scripts").mkdir()
    target = shutil.copy(script, tmp_path / "scripts")
    python = tmp_path / ".envs/launcher/bin/python"
    python.parent.mkdir(parents=True)
    python.write_text(f'#!/bin/bash\nexec "{sys.executable}" "$@"\n')
    python.chmod(0o755)
    (tmp_path / "configs").mkdir()
    (tmp_path / "configs/local.yaml").write_text("sdk: sdk dir\navd_home: devices\navd: TestAVD\n")
    sdk = tmp_path / "sdk dir"
    for path in ("cmdline-tools/latest/bin/sdkmanager", "platform-tools/adb", "emulator/emulator"):
        file = sdk / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("#!/bin/bash\nexit 0\n")
        file.chmod(0o755)
    manager = sdk / "cmdline-tools/latest/bin/avdmanager"
    manager.write_text('#!/bin/bash\necho "$*" >> calls\ntouch "$ANDROID_AVD_HOME/TestAVD.ini"\n')
    manager.chmod(0o755)
    (tmp_path / "evaluate.py").write_text(
        'import sys\nassert sys.argv[1:] == ["androidworld", "--setup"]\n'
        'with open("setups", "a") as target: target.write("setup\\n")\n'
    )
    for _ in range(2):
        subprocess.run(["bash", str(target)], check=True, cwd=tmp_path)
    calls = (tmp_path / "calls").read_text().splitlines()
    assert (tmp_path / "setups").read_text().splitlines() == ["setup"]
    assert len(calls) == 1
    assert "pixel_6" in calls[0] and "system-images;android-33;google_apis;x86_64" in calls[0]
    assert "--force" not in calls[0]
