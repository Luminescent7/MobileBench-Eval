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
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9999")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9999")
    monkeypatch.setattr(aw.subprocess, "Popen", Mock(return_value=emulator))
    monkeypatch.setattr(aw, "_check_ports", Mock())
    plan = {"root": str(tmp_path), "local": {"adb": "adb", "emulator": "emulator", "avd": "Test"}}
    with pytest.raises(RuntimeError, match="emulator"):
        with aw._emulator(plan):
            pytest.fail("A dead emulator should not reach the evaluator")
    emulator.wait.assert_called_once()
    child_env = aw.subprocess.Popen.call_args.kwargs["env"]
    assert "http_proxy" not in child_env and "HTTP_PROXY" not in child_env
    assert aw.os.environ["http_proxy"] == "http://127.0.0.1:9999"
    cmd = aw.subprocess.Popen.call_args.args[0]
    assert "-grpc-use-jwt" in cmd
    allowlist = aw.Path(cmd[cmd.index("-grpc-allowlist") + 1])
    methods = aw.json.loads(allowlist.read_text())["unprotected"]
    assert set(methods) == {
        f"/android.emulation.control.EmulatorController/{method}"
        for method in ("getStatus", "getScreenshot", "sendKey", "sendTouch")
    }


def test_emulator_port_check_allows_a_finished_connection_but_not_a_listener():
    import socket

    with socket.create_server(("127.0.0.1", 0)) as server:
        address = server.getsockname()
        with pytest.raises(RuntimeError, match="free local port"):
            aw._check_ports(address[1])
        with socket.create_connection(address, timeout=2) as client:
            peer, _ = server.accept()
            peer.close()
            assert client.recv(1) == b""
    aw._check_ports(address[1])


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


def test_avd_pending_initialization_and_private_temp(tmp_path, monkeypatch):
    from mobilebench.plan import environment

    home = tmp_path / "avd"
    home.mkdir()
    local = {"sdk": str(tmp_path / "sdk"), "avd_home": str(home), "avd": "Pixel"}
    plan = {"benchmark": "androidworld", "agent_url": "http://127.0.0.1:18000", "local": local}
    monkeypatch.setenv("TMPDIR", "/tmp")
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.setenv("NO_PROXY", "storage.googleapis.com")
    worker = environment(plan)
    assert worker["TMPDIR"] == str(home / "tmp")
    assert worker["NO_PROXY"] == worker["no_proxy"]
    assert set(worker["no_proxy"].split(",")) == {"localhost", "127.0.0.1", "storage.googleapis.com"}
    assert not (home / "tmp").exists()  # Just reading the plan creates no files.
    with pytest.raises(FileNotFoundError, match="Pixel"):
        aw.require_avd(local)
    (home / "Pixel.ini").touch()
    aw.require_avd(local)  # An externally provisioned AVD has no marker.
    (home / "Pixel.mobilebench-pending").touch()
    with pytest.raises(RuntimeError, match="setup_androidworld"):
        aw.require_avd(local)
    aw.require_avd(local, setup=True)


def test_forwarder_cache_is_optional_verified_and_exact(tmp_path, monkeypatch):
    import hashlib
    from urllib.request import Request, build_opener

    url = "https://storage.googleapis.com/android_env-tasks/2024.05.13-accessibility_forwarder.apk"
    apk = tmp_path / url.rsplit("/", 1)[1]
    assert aw._cached_forwarder(tmp_path) is None
    apk.write_bytes(b"damaged")
    with pytest.raises(ValueError, match="SHA-256"):
        aw._cached_forwarder(tmp_path)
    monkeypatch.setattr(aw, "_FORWARDER_SHA256", hashlib.sha256(b"verified").hexdigest())
    apk.write_bytes(b"verified")
    handler = aw._cached_forwarder(tmp_path)
    apk.write_bytes(b"changed after verification")
    with build_opener(handler).open(url) as response:
        assert response.status == 200 and response.read() == b"verified"
    assert handler.default_open(Request(url + "?other")) is None
    assert handler.default_open(Request(url, method="POST")) is None


def test_app_snapshots_survive_a_cold_boot_and_missing_data_blocks_evaluation():
    native, backup = "/native/snapshots", "/data/local/mobilebench/snapshots"
    packages = ["one", "two"]
    directories = {native, native + "/one", native + "/two"}
    files = Mock()
    files.check_directory_exists.side_effect = lambda path, controller: path in directories

    def copy(src, dst, controller):
        directories.update(path.replace(src, dst) for path in list(directories) if path.startswith(src))

    files.copy_dir.side_effect = copy
    aw._sync_snapshots(None, files, native, packages, setup=True)
    files.copy_dir.assert_called_once_with(native, backup, None)
    directories.difference_update({native, native + "/one", native + "/two"})
    aw._sync_snapshots(None, files, native, packages, setup=False)
    assert native + "/one" in directories and native + "/two" in directories
    aw._sync_snapshots(None, files, native, packages, setup=False)
    assert files.copy_dir.call_count == 2
    directories.clear()
    with pytest.raises(RuntimeError, match="snapshot"):
        aw._sync_snapshots(None, files, native, packages, setup=False)
    directories.update({native, native + "/one"})
    with pytest.raises(RuntimeError, match="two"):
        aw._sync_snapshots(None, files, native, packages, setup=True)
