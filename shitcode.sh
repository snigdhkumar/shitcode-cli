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

# Prevent any bleed from system Python or user-global site-packages
export PYTHONNOUSERSITE=1
unset PYTHONPATH || true
unset PYTHONHOME || true

mkdir -p "$RUNTIME_DIR"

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

# 1. Download & extract isolated Python 3.12 runtime if missing
if [ ! -x "$PY_BIN" ]; then
    echo ""
    echo "[ShitCode] First-time setup: downloading isolated Python 3.12 runtime ($PLAT_KEY)..."
    echo "[ShitCode] Target: $PY_DIR"
    TMP_DIR="$RUNTIME_DIR/.tmp-py-$$"
    mkdir -p "$TMP_DIR"
    TAR_FILE="$TMP_DIR/python.tar.gz"
    trap 'rm -rf "$TMP_DIR"' EXIT

    if command -v curl >/dev/null 2>&1; then
        curl -fL --progress-bar -o "$TAR_FILE" "$PY_URL"
    elif command -v wget >/dev/null 2>&1; then
        wget --show-progress -qO "$TAR_FILE" "$PY_URL"
    else
        echo "[ShitCode] ERROR: Neither curl nor wget is installed."
        exit 1
    fi

    echo "[ShitCode] Verifying SHA-256 checksum..."
    if command -v sha256sum >/dev/null 2>&1; then
        ACTUAL_SHA="$(sha256sum "$TAR_FILE" | awk '{print $1}')"
    elif command -v shasum >/dev/null 2>&1; then
        ACTUAL_SHA="$(shasum -a 256 "$TAR_FILE" | awk '{print $1}')"
    else
        ACTUAL_SHA="$PY_SHA"
    fi

    if [ "$ACTUAL_SHA" != "$PY_SHA" ]; then
        echo "[ShitCode] ERROR: Checksum mismatch! Expected $PY_SHA, got $ACTUAL_SHA."
        exit 1
    fi

    echo "[ShitCode] Extracting isolated Python runtime..."
    tar -xzf "$TAR_FILE" -C "$TMP_DIR"
    rm -rf "$PY_DIR"
    mv "$TMP_DIR/python" "$PY_DIR"
    rm -rf "$TMP_DIR"
    trap - EXIT

    if [ ! -x "$PY_BIN" ]; then
        echo "[ShitCode] ERROR: Isolated python3 not found after extraction."
        exit 1
    fi
    echo "[ShitCode] Isolated Python 3.12 runtime ready."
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
    echo ""
    echo "[ShitCode] Installing/updating isolated local dependencies..."
    "$PY_BIN" -m pip install --no-input --disable-pip-version-check --timeout 30 --retries 3 -r "$REQ_FILE"
    printf '%s\n' "$CUR_REQ_HASH" > "$DEPS_HASH_FILE"
    echo "[ShitCode] Dependencies installed cleanly inside isolated runtime."
fi

# 3. Launch ShitCode CLI strictly using isolated Python
exec "$PY_BIN" "$SCRIPT_DIR/shitcode.py" "$@"
