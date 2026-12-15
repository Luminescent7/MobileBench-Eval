"""Own only this run's subprocesses. Each benchmark uses a separate interpreter."""

from contextlib import contextmanager, suppress, ExitStack
import os
from pathlib import Path
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from urllib.request import ProxyHandler, HTTPSHandler, build_opener

from .plan import ROOT, source, environment


@contextmanager
def process(command, **kwargs):
    child = subprocess.Popen(command, start_new_session=True, **kwargs)
    try:
        yield child
    finally:
        if child.poll() is None:
            with suppress(ProcessLookupError):
                os.killpg(child.pid, signal.SIGTERM)
            try:
                child.wait(timeout=45)
            except subprocess.TimeoutExpired:
                with suppress(ProcessLookupError):
                    os.killpg(child.pid, signal.SIGKILL)
                child.wait()


def wait_ready(url, child=None, api_port=None):
    # Only for our own loopback gateway with the upstream self-signed certificate.
    opener = build_opener(ProxyHandler({}), HTTPSHandler(context=ssl._create_unverified_context()))
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        if child and child.poll() is not None:
            raise RuntimeError("MobileGym preview exited early")
        try:
            if api_port:
                with socket.create_connection(("127.0.0.1", api_port), timeout=1):
                    pass
            with opener.open(url, timeout=2) as response:
                if response.status == 200:
                    return
        except OSError:
            time.sleep(0.25)
    raise TimeoutError(f"MobileGym did not start at {url}")


@contextmanager
def frontend(plan, env, log):
    src, local = source("mobilegym"), plan["local"]
    port = local["gym_port"]
    large = plan["config"]["parallel"] > 8
    for number in [port, port + 1] if large else [port]:
        with socket.socket() as check:
            check.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            check.bind(("127.0.0.1", number))
    if not (src / "dist/index.html").is_file() or not (src / "mobilegym-data").is_dir():
        raise RuntimeError("Run scripts/setup.sh mobilegym to prepare the GUI and data")
    marker = src / "dist/.upstream-sha"
    if not marker.is_file() or marker.read_text().strip() != plan["upstream"]:
        raise RuntimeError("Rebuild the pinned MobileGym GUI with scripts/setup.sh mobilegym")
    if not large:
        url = f"http://127.0.0.1:{port}"
        cmd = ["npm", "run", "preview", "--", "--host", "127.0.0.1", "--port", str(port), "--strictPort"]
        with process(cmd, cwd=src, env=env, stdout=log, stderr=subprocess.STDOUT) as preview:
            wait_ready(url, preview)
            yield url
        return

    # The upstream script stops services using files in the working tree. Give it
    # private PID files, logs and a localhost-only deployment configuration.
    with tempfile.TemporaryDirectory(dir=ROOT / "cache") as directory:
        work = Path(directory)
        for folder in ("dist", "mobilegym-data", "web"):
            (work / folder).symlink_to(src / folder, target_is_directory=True)
        shutil.copytree(src / "scripts/server", work / "scripts/server")
        conf = Path(".nginx/nginx.source.conf")
        (work / ".nginx").mkdir()
        (work / conf).write_text(
            (src / conf).read_text().replace("listen __PORT__", "listen 127.0.0.1:__PORT__")
        )
        mime = Path(local["nginx"]).parent.parent / "conf/mime.types"
        if mime.exists():
            shutil.copy(mime, work / ".nginx")
        gateway_env = dict(env, PYTHON_BIN=str(ROOT / ".envs/mobilegym/bin/python"), NGINX_BIN=local["nginx"])

        def gateway(arg):
            subprocess.run(
                ["bash", "scripts/server/start_nginx_gateway.sh", arg],
                cwd=work,
                env=gateway_env,
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
            )

        try:
            gateway(str(port))
            url = f"https://127.0.0.1:{port}"
            wait_ready(url, api_port=port + 1)
            yield url
        finally:
            gateway("stop")


def launch(plan, manifest, setup=False):
    bench = plan["benchmark"]
    python = ROOT / ".envs" / bench / "bin/python"
    if not python.exists():
        raise FileNotFoundError(f"Run bash scripts/setup.sh {bench}")
    env = environment(plan)
    cwd = source(bench)
    if bench == "androidworld":
        from .androidworld import require_avd

        require_avd(plan["local"], setup=setup)
        Path(env["TMPDIR"]).mkdir(mode=0o700, exist_ok=True)
        cwd = ROOT
        marker = ROOT / ".envs/androidworld/upstream.sha"
        if not marker.is_file() or marker.read_text().strip() != plan["upstream"]:
            raise RuntimeError("Rebuild the AndroidWorld wheel with scripts/setup.sh androidworld")
    command = [python, "-B", "-m", "mobilebench." + bench, manifest]
    with ExitStack() as stack:
        if setup:
            command.append("--setup")
            log = sys.stdout.buffer
        else:
            log = stack.enter_context((Path(plan["run"]) / "console.log").open("ab", buffering=0))
        if bench == "mobilegym":
            env["MOBILEBENCH_ENV_URL"] = stack.enter_context(frontend(plan, env, log))
        with process(command, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as worker:
            for line in worker.stdout:
                log.write(line)
                if setup:
                    log.flush()
                else:
                    sys.stdout.buffer.write(line)
                    sys.stdout.buffer.flush()
            if code := worker.wait():
                raise subprocess.CalledProcessError(code, command)
