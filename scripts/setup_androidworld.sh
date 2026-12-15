#!/usr/bin/env bash
# Linux x86_64. The Android SDK manager asks for any outstanding licenses.
set -euo pipefail
cd "$(dirname "$0")/.."
python=.envs/launcher/bin/python
settings=$("$python" - <<'PY'
from pathlib import Path
import yaml

path = Path("configs/local.yaml")
local = (yaml.safe_load(path.read_text()) or {}) if path.exists() else {}
for key, default in [("sdk", "cache/sdk"), ("avd_home", "cache/androidworld")]:
    print(Path(local.get(key) or default).expanduser().resolve())
print(local.get("avd") or "AndroidWorldAvd")
PY
)
mapfile -t paths <<< "$settings"
export ANDROID_HOME="${paths[0]}" ANDROID_SDK_ROOT="${paths[0]}" ANDROID_AVD_HOME="${paths[1]}"
avd="${paths[2]}"
tools="$ANDROID_HOME/cmdline-tools"
mkdir -p "$tools" "$ANDROID_AVD_HOME" cache
if [[ ! -x "$tools/latest/bin/sdkmanager" ]]; then
    archive=cache/sdk-tools.zip
    checksum=2d2d50857e4eb553af5a6dc3ad507a17adf43d115264b1afc116f95c92e5e258
    if ! echo "$checksum  $archive" | sha256sum -c --status; then
        curl -fL --retry 3 -o "$archive" \
            https://dl.google.com/android/repository/commandlinetools-linux-11076708_latest.zip
        echo "$checksum  $archive" | sha256sum -c
    fi
    unzip -q "$archive" -d "$tools"
    mv -T "$tools/cmdline-tools" "$tools/latest"
fi
export PATH="$tools/latest/bin:$ANDROID_HOME/platform-tools:$ANDROID_HOME/emulator:$PATH"
image='system-images;android-33;google_apis;x86_64'
sdkmanager --sdk_root="$ANDROID_HOME" 'platform-tools' 'emulator' 'platforms;android-33' \
    'build-tools;33.0.0' "$image"
if [[ ! -x "$ANDROID_HOME/platform-tools/adb" || ! -x "$ANDROID_HOME/emulator/emulator" ]]; then
    echo 'Android SDK installation incomplete. Check the sdkmanager output.' >&2
    exit 1
fi
pending="$ANDROID_AVD_HOME/$avd.mobilebench-pending"
if [[ ! -f "$ANDROID_AVD_HOME/$avd.ini" ]]; then
    # "no" declines a custom hardware profile. Never overwrite a configured AVD.
    touch "$pending"
    avdmanager create avd --name "$avd" --device pixel_6 --package "$image" <<< no
fi
if [[ -f "$pending" ]]; then
    "$python" evaluate.py androidworld --setup
    mv -f "$pending" "$ANDROID_AVD_HOME/$avd.mobilebench-ready"
else
    echo "Reusing $avd. Only run evaluate.py androidworld --setup for an uninitialized AVD."
fi
