#!/usr/bin/env bash
# Run after installing the pinned MobileGym Python environment.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
root=$PWD
gym="$root/upstream/mobilegym"
python="$root/.envs/mobilegym/bin/python"
export PLAYWRIGHT_BROWSERS_PATH="$root/cache/playwright"
mkdir -p cache data

download_verified() {
    local url=$1 sha256=$2 archive="cache/${1##*/}"
    if [[ -f "$archive" ]] && echo "$sha256  $archive" | sha256sum --status -c; then
        return
    fi
    curl -fL --retry 3 -o "$archive.part" "$url"
    echo "$sha256  $archive.part" | sha256sum -c
    mv "$archive.part" "$archive"
}

# The official gateway uses the separate "http2 on" directive added in 1.25.1.
supports_gateway() {
    local info
    info=$("$1" -V 2>&1) || return 1
    [[ "$info" == *--with-http_ssl_module* && "$info" == *--with-http_v2_module* ]] || return 1
    [[ "$info" =~ nginx/([0-9.]+) ]] || return 1
    printf '%s\n' 1.25.1 "${BASH_REMATCH[1]}" | sort -V -C
}

nginx="$root/cache/nginx"
candidate=nginx
if [[ -e "$nginx/sbin/nginx" ]]; then
    candidate="$nginx/sbin/nginx"
fi
if ! supports_gateway "$candidate"; then
    # SHA-256 of the nginx.org release signed by 43387825DDB1BB97EC36BA5D007C8D7C15D87369.
    download_verified https://nginx.org/download/nginx-1.30.9.tar.gz \
        ac9d2bdee6da1f98e12eedf25775048dab2ca2253a4979f54f0402eaaf414039
    (
        build=$(mktemp -d "$root/cache/nginx-build.XXXXXXXX")
        trap 'rm -rf -- "$build"' EXIT
        tar -xzf cache/nginx-1.30.9.tar.gz -C "$build" --strip-components=1
        cd "$build"
        # Avoid mixing Conda's pcre2-config and OpenSSL with system libraries.
        export PATH=/usr/bin:/bin
        ./configure --prefix="$nginx" --with-http_ssl_module --with-http_v2_module
        make -j4
        make install
    )
    supports_gateway "$nginx/sbin/nginx"
fi

if [[ ! -d data/mobilegym-data ]]; then
    download_verified https://github.com/Purewhiter/mobilegym/releases/download/data-v0.1.0/mobilegym-data-v0.1.0.tar.gz \
        933a8499c71450f135eda70f9107af72b56b42181fc62de76ed1aa4c513a603c
    staging=$(mktemp -d data/mobilegym.XXXXXXXX)
    tar -xzf cache/mobilegym-data-v0.1.0.tar.gz -C "$staging" --no-same-owner
    mv -T "$staging/mobilegym-data" data/mobilegym-data
    rmdir "$staging"
fi
if [[ ! -e "$gym/mobilegym-data" && ! -L "$gym/mobilegym-data" ]]; then
    ln -s ../../data/mobilegym-data "$gym/mobilegym-data"
fi
if [[ "$(readlink "$gym/mobilegym-data")" != ../../data/mobilegym-data || ! -f data/mobilegym-data/NOTICE ]]; then
    echo "Expected upstream/mobilegym/mobilegym-data to link to the release in data/mobilegym-data" >&2
    exit 1
fi

"$python" -m playwright install chromium
(
    cd "$gym"
    commit=$(git rev-parse HEAD)
    if [[ ! -x node_modules/.bin/vite || ! -f dist/index.html || $(cat dist/.upstream-sha 2>/dev/null) != "$commit" ]]; then
        # The official runner uses Playwright's Chromium. Puppeteer is a dev dependency.
        PUPPETEER_SKIP_DOWNLOAD=true npm ci --cache "$root/cache/npm" --no-audit --no-fund
        npm run build
        echo "$commit" > dist/.upstream-sha
    fi
)
