#!/usr/bin/env bash
# ShitCode CLI Uninstaller for Linux
set -euo pipefail

YES=0
KEEP_DATA=0
for arg in "$@"; do
    case "$arg" in
        -y|--yes) YES=1 ;;
        --keep-data) KEEP_DATA=1 ;;
    esac
done

SCRIPT_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" >/dev/null 2>&1 && pwd)"
INSTALL_DIR="${SHITCODE_INSTALL_DIR:-$HOME/.local/share/shitcode-cli}"
if [ -f "$SCRIPT_DIR/shitcode.py" ]; then
    INSTALL_DIR="$SCRIPT_DIR"
fi
BIN_LINK="$HOME/.local/bin/shitcode"

echo ""
echo "ShitCode CLI Uninstaller"
echo "Install folder: $INSTALL_DIR"
echo ""

if [ "$YES" -ne 1 ]; then
    printf "Remove ShitCode CLI from your PC? [y/N]: "
    read -r ans || ans=""
    case "$ans" in
        y|Y|yes|YES) ;;
        *)
            echo "Uninstall cancelled."
            exit 0
            ;;
    esac
fi

# 1. Remove global symlink
if [ -L "$BIN_LINK" ] || [ -f "$BIN_LINK" ]; then
    rm -f "$BIN_LINK"
    echo "[+] Removed $BIN_LINK"
fi

# 2. Remove tagged PATH lines from shell rc files
for rc in "$HOME/.bashrc" "$HOME/.zshrc" "$HOME/.profile"; do
    if [ -f "$rc" ] && grep -q "# shitcode-cli" "$rc" 2>/dev/null; then
        tmp_rc="${rc}.shitcode-tmp-$$"
        grep -v "# shitcode-cli" "$rc" > "$tmp_rc" || true
        mv "$tmp_rc" "$rc"
        echo "[+] Cleaned PATH entry in $rc"
    fi
done

# 3. Remove installation directory
if [ -d "$INSTALL_DIR" ]; then
    if [ "$KEEP_DATA" -eq 1 ]; then
        find "$INSTALL_DIR" -mindepth 1 -maxdepth 1 \
            ! -name "config.json" ! -name "skills" ! -name ".shitcode" \
            -exec rm -rf {} +
        echo "[+] Uninstalled ShitCode CLI (kept config.json, skills/, and .shitcode/ in $INSTALL_DIR)."
    else
        rm -rf "$INSTALL_DIR"
        echo "[+] ShitCode CLI has been uninstalled."
    fi
else
    echo "[*] Install folder already removed."
fi

echo "Restart your shell to refresh PATH."
echo ""
