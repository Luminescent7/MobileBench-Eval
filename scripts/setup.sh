#!/usr/bin/env bash
# Linux. Pick one benchmark, or install all (SDK license prompts come last).
set -euo pipefail
cd "$(dirname "$0")/.."
root=$PWD
target=${1:-all}
case "$target" in
    all|androidworld|mobileworld|mobilegym|launcher) ;;
    *) echo "Usage: bash scripts/setup.sh [all|launcher|androidworld|mobileworld|mobilegym]" >&2; exit 2 ;;
esac
uv=${UV_BIN:-uv}
export UV_CACHE_DIR="$root/cache/uv" UV_PYTHON_INSTALL_DIR="$root/cache/python"
mkdir -p .envs cache
venv() {
    if [[ ! -x .envs/$1/bin/python ]]; then
        "$uv" venv --python "$2" ".envs/$1"
    fi
}
checkout() {
    git submodule update --init -- "upstream/$1"
    .envs/launcher/bin/python -B -c 'from mobilebench.plan import verify_source; import sys; print(verify_source(sys.argv[1]))' "$2"
}
venv launcher 3.12
"$uv" pip install --python .envs/launcher/bin/python PyYAML pytest pillow
if [[ "$target" == mobilegym || "$target" == all ]]; then
    checkout mobilegym mobilegym
    venv mobilegym 3.12
    "$uv" pip install --python .envs/mobilegym/bin/python -r upstream/mobilegym/bench_env/requirements.txt \
        'playwright==1.62.0' requests httpx uvicorn 'starlette==0.52.1'
    bash scripts/setup_mobilegym.sh
fi
if [[ "$target" == mobileworld || "$target" == all ]]; then
    checkout MobileWorld mobileworld
    UV_PROJECT_ENVIRONMENT="$root/.envs/mobileworld" "$uv" sync --project upstream/MobileWorld --frozen --python 3.12
    docker_bin=$(.envs/launcher/bin/python -B -c 'from mobilebench.plan import local_settings; print(local_settings()["docker"])')
    image=$(.envs/launcher/bin/python -B -c 'from mobilebench.plan import local_settings; print(local_settings()["mobileworld_image"])')
    "$docker_bin" image inspect "$image" >/dev/null || "$docker_bin" pull "$image"
fi
if [[ "$target" == androidworld || "$target" == all ]]; then
    checkout android_world androidworld
    venv androidworld 3.11
    python=.envs/androidworld/bin/python
    "$uv" pip install --python "$python" -r upstream/android_world/requirements.txt pillow 'setuptools<81' wheel
    # Official setup.py generates protobuf bindings. Build a pristine archive so
    # that the editable checkout contains no generated Python modules.
    (
        build=$(mktemp -d "$root/cache/aw-build.XXXXXXXX")
        trap 'rm -rf -- "$build"' EXIT
        git -C upstream/android_world archive HEAD | tar -x -C "$build"
        "$uv" pip install --no-build-isolation --no-deps --reinstall --python "$python" "$build"
        git -C upstream/android_world rev-parse HEAD > .envs/androidworld/upstream.sha
    )
    bash scripts/setup_androidworld.sh
fi
