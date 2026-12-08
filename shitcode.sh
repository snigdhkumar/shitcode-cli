#!/usr/bin/env bash
# ShitCode Local Client Launcher for Linux
set -euo pipefail

export SHITCODE_CALLER_CWD="$(pwd)"

# Resolve real script directory even when invoked via ~/.local/bin/shitcode symlink
SOURCE="${BASH_SOURCE[0]}"
while [ -L "$SOURCE" ]; do
    DIR="$(cd -P "$(dirname "$SOURCE")" >/dev/null 2>&1 && pwd)"
    SOURCE="$(readlink "$SOURCE")"
    [[ "$SOURCE" != /* ]] && SOURCE="$DIR/$SOURCE"
done
SCRIPT_DIR="$(cd -P "$(dirname "$SOURCE")" >/dev/null 2>&1 && pwd)"

RUNTIME_DIR="${SHITCODE_RUNTIME_DIR:-$SCRIPT_DIR/resources}"
PY_DIR="$RUNTIME_DIR/python"
PY_BIN="$PY_DIR/bin/python3"
DEPS_HASH_FILE="$RUNTIME_DIR/.deps_hash"
REQ_FILE="$SCRIPT_DIR/requirements.txt"
LOGS_DIR="$SCRIPT_DIR/logs"
SETUP_LOG="$LOGS_DIR/setup.log"
export PLAYWRIGHT_BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH:-$SCRIPT_DIR/.browsers}"

# Prevent any bleed from system Python or user-global site-packages
export PYTHONNOUSERSITE=1
unset PYTHONPATH || true
unset PYTHONHOME || true

mkdir -p "$RUNTIME_DIR" "$LOGS_DIR"

SETUP_ONLY=0
if [ "${1:-}" = "--setup-only" ]; then
    SETUP_ONLY=1
fi

# Detect musl/Alpine Linux early with a clear message
if command -v ldd >/dev/null 2>&1; then
    if ldd --version 2>&1 | grep -qi "musl"; then
        echo "[ShitCode] ERROR: musl-based Linux (e.g. Alpine) is not supported by the glibc standalone runtime."
        echo "[ShitCode] Please use a glibc-based distro (Ubuntu/Debian/Fedora/Arch) or run with system Python 3.12."
        exit 1
    fi
fi

ARCH="$(uname -m)"
case "$ARCH" in
    x86_64|amd64)
        PLAT_KEY="linux-x64"
        PY_URL="https://github.com/astral-sh/python-build-standalone/releases/download/20261201/cpython-3.12.16%2B20261201-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz"
        PY_SHA="9c494efad4224aa6f6ed2e0083ff26abd2a743c6698451fd99758974b453a617"
        ;;
    aarch64|arm64)
        PLAT_KEY="linux-arm64"
        PY_URL="https://github.com/astral-sh/python-build-standalone/releases/download/20261201/cpython-3.12.16%2B20261201-aarch64-unknown-linux-gnu-install_only_stripped.tar.gz"
        PY_SHA="75e8448caee1ad84d8ed3b923e7f48046da746b5f944acc9ff0834b5d27d4f67"
        ;;
    *)
        echo "[ShitCode] ERROR: Unsupported CPU architecture: $ARCH"
        exit 1
        ;;
esac

# 1. Download & extract isolated Python 3.12 runtime if missing or runtime_id changed
RUNTIME_ID_FILE="$RUNTIME_DIR/.runtime_id"
MANIFEST_FILE="$SCRIPT_DIR/core/runtime_manifest.json"
BOOTSTRAP_LOCK="$RUNTIME_DIR/.bootstrap.lock"
EXPECTED_RUNTIME_ID=""
if [ -f "$MANIFEST_FILE" ] && command -v python3 >/dev/null 2>&1; then
    EXPECTED_RUNTIME_ID="$(MANIFEST_FILE="$MANIFEST_FILE" PLAT_KEY="$PLAT_KEY" python3 -c 'import json,os; m=json.load(open(os.environ["MANIFEST_FILE"])); print(m.get("platforms",{}).get(os.environ["PLAT_KEY"],{}).get("runtime_id",""))' 2>/dev/null || true)"
fi
SAVED_RUNTIME_ID=""
if [ -f "$RUNTIME_ID_FILE" ]; then
    SAVED_RUNTIME_ID="$(tr -d '[:space:]' < "$RUNTIME_ID_FILE")"
fi

NEED_RUNTIME=0
if [ ! -x "$PY_BIN" ]; then
    NEED_RUNTIME=1
elif [ -n "$EXPECTED_RUNTIME_ID" ] && [ "$SAVED_RUNTIME_ID" != "$EXPECTED_RUNTIME_ID" ]; then
    NEED_RUNTIME=1
fi

if [ "$NEED_RUNTIME" -eq 1 ]; then
    echo "  [runtime] Setting up isolated runtime ($PLAT_KEY)..."
    echo "$$" > "$BOOTSTRAP_LOCK"
    TMP_DIR="$RUNTIME_DIR/.tmp-py-$$"
    mkdir -p "$TMP_DIR"
    TAR_FILE="$TMP_DIR/python.tar.gz"
    trap 'rm -rf "$TMP_DIR" "$BOOTSTRAP_LOCK"' EXIT

    if command -v curl >/dev/null 2>&1; then
        curl -fsSL -o "$TAR_FILE" "$PY_URL" >>"$SETUP_LOG" 2>&1
    elif command -v wget >/dev/null 2>&1; then
        wget -qO "$TAR_FILE" "$PY_URL" >>"$SETUP_LOG" 2>&1
    else
        echo "  [error] Neither curl nor wget is installed."
        exit 1
    fi

    if command -v sha256sum >/dev/null 2>&1; then
        ACTUAL_SHA="$(sha256sum "$TAR_FILE" | awk '{print $1}')"
    elif command -v shasum >/dev/null 2>&1; then
        ACTUAL_SHA="$(shasum -a 256 "$TAR_FILE" | awk '{print $1}')"
    else
        ACTUAL_SHA="$PY_SHA"
    fi

    if [ "$ACTUAL_SHA" != "$PY_SHA" ]; then
        echo "  [error] Runtime integrity verification failed."
        exit 1
    fi

    tar -xzf "$TAR_FILE" -C "$TMP_DIR" >>"$SETUP_LOG" 2>&1
    rm -rf "$PY_DIR"
    mv "$TMP_DIR/python" "$PY_DIR"
    rm -rf "$TMP_DIR" "$BOOTSTRAP_LOCK"
    trap - EXIT

    if [ ! -x "$PY_BIN" ]; then
        echo "  [error] Runtime binary missing after extraction."
        exit 1
    fi
    if [ -n "$EXPECTED_RUNTIME_ID" ]; then
        printf '%s\n' "$EXPECTED_RUNTIME_ID" > "$RUNTIME_ID_FILE"
    fi
    rm -f "$DEPS_HASH_FILE"
fi

# 2. Sync isolated pip dependencies when requirements.txt changes
if command -v sha256sum >/dev/null 2>&1; then
    CUR_REQ_HASH="$(sha256sum "$REQ_FILE" | awk '{print $1}')"
elif command -v shasum >/dev/null 2>&1; then
    CUR_REQ_HASH="$(shasum -a 256 "$REQ_FILE" | awk '{print $1}')"
else
    CUR_REQ_HASH="$(wc -c < "$REQ_FILE")"
fi

SAVED_REQ_HASH=""
if [ -f "$DEPS_HASH_FILE" ]; then
    SAVED_REQ_HASH="$(cat "$DEPS_HASH_FILE" | tr -d '[:space:]')"
fi

if [ "$CUR_REQ_HASH" != "$SAVED_REQ_HASH" ]; then
    echo "  [deps] Installing local dependencies..."
    if ! "$PY_BIN" -m pip install --quiet --no-input --disable-pip-version-check --no-warn-script-location --timeout 45 --retries 3 -r "$REQ_FILE" >>"$SETUP_LOG" 2>&1; then
        echo "  [error] Dependency setup failed. See $SETUP_LOG for details."
        exit 1
    fi
    printf '%s\n' "$CUR_REQ_HASH" > "$DEPS_HASH_FILE"
fi

if [ "$SETUP_ONLY" -eq 1 ]; then
    if ! SC_SCRIPT_DIR="$SCRIPT_DIR" "$PY_BIN" -c "import os, sys; sys.path.insert(0, os.environ['SC_SCRIPT_DIR']); from core.browser_installer import is_browser_ready; sys.exit(0 if is_browser_ready() else 1)" >/dev/null 2>&1; then
        echo "  [browser] Installing Chromium automation engine..."
        "$PY_BIN" -m playwright install chromium chromium-headless-shell >>"$SETUP_LOG" 2>&1 || \
            "$PY_BIN" -m playwright install chromium >>"$SETUP_LOG" 2>&1 || true
    fi
    exit 0
fi

# 3. Launch ShitCode CLI strictly using isolated Python
exec "$PY_BIN" "$SCRIPT_DIR/shitcode.py" "$@"
