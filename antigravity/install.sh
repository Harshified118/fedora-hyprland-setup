#!/usr/bin/env bash
# install.sh — Antigravity Desktop App native install
# Usage: ./install.sh /path/to/Antigravity.tar.gz
#
# What this does:
#   1. Extracts the tarball to ~/Applications/Antigravity
#   2. Extracts the 512x512 icon from resources/app.asar (Python)
#   3. Installs and registers a XDG desktop entry
#   4. Registers the antigravity:// URL scheme
#   5. Creates a ~/.local/bin/antigravity symlink for terminal use
#
# Tested on: Fedora 45 + Hyprland (Wayland), Antigravity v2.36.0

set -euo pipefail

TARBALL="${1:-}"
INSTALL_DIR="$HOME/Applications/Antigravity"
BIN_LINK="$HOME/.local/bin/antigravity"
ICON_DIR="$HOME/.local/share/icons/hicolor/512x512/apps"
DESKTOP_DIR="$HOME/.local/share/applications"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# ── Validate ──────────────────────────────────────────────────────────────────
if [[ -z "$TARBALL" ]]; then
    echo "Usage: $0 /path/to/Antigravity.tar.gz" >&2
    exit 1
fi
if [[ ! -f "$TARBALL" ]]; then
    echo "Error: file not found: $TARBALL" >&2
    exit 1
fi
command -v python3 >/dev/null 2>&1 || { echo "python3 is required (dnf install python3)"; exit 1; }
command -v update-desktop-database >/dev/null 2>&1 || { echo "update-desktop-database is required (dnf install desktop-file-utils)"; exit 1; }

# ── 1. Extract tarball ────────────────────────────────────────────────────────
echo "[1/5] Extracting $TARBALL …"
TMP_EXTRACT="$(mktemp -d)"
trap 'rm -rf "$TMP_EXTRACT"' EXIT

tar -xzf "$TARBALL" -C "$TMP_EXTRACT"

# Find the extracted top-level directory (usually Antigravity-x64)
EXTRACTED="$(find "$TMP_EXTRACT" -maxdepth 1 -mindepth 1 -type d | head -n1)"
if [[ -z "$EXTRACTED" ]]; then
    echo "Error: could not find extracted directory inside tarball." >&2
    exit 1
fi

if [[ -d "$INSTALL_DIR" ]]; then
    echo "  → $INSTALL_DIR already exists, removing old version …"
    rm -rf "$INSTALL_DIR"
fi

mkdir -p "$(dirname "$INSTALL_DIR")"
mv "$EXTRACTED" "$INSTALL_DIR"
chmod +x "$INSTALL_DIR/antigravity"
echo "  → Installed to $INSTALL_DIR"

# ── 2. Extract icon from app.asar ─────────────────────────────────────────────
echo "[2/5] Extracting icon from app.asar …"
mkdir -p "$ICON_DIR"
python3 - <<'PYEOF'
import struct, json, sys, os

asar = os.path.expanduser("~/Applications/Antigravity/resources/app.asar")
out  = os.path.expanduser("~/.local/share/icons/hicolor/512x512/apps/antigravity.png")

with open(asar, "rb") as f:
    sizes = struct.unpack("<4I", f.read(16))
    header = json.loads(f.read(sizes[3]).decode("utf-8"))
    base_offset = 8 + sizes[1]
    node = header["files"]["icon.png"]
    f.seek(base_offset + int(node["offset"]))
    data = f.read(node["size"])

with open(out, "wb") as f:
    f.write(data)
os.chmod(out, 0o644)
print(f"  → Icon saved: {out} ({len(data)} bytes)")
PYEOF

if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" 2>/dev/null || true
fi

# ── 3. Install desktop entry ───────────────────────────────────────────────────
echo "[3/5] Installing desktop entry …"
mkdir -p "$DESKTOP_DIR"
sed "s|__INSTALL_DIR__|$INSTALL_DIR|g" "$SCRIPT_DIR/antigravity.desktop" \
    > "$DESKTOP_DIR/antigravity.desktop"
# Rewrite Icon= to absolute path so all launchers resolve it
sed -i "s|^Icon=.*|Icon=$ICON_DIR/antigravity.png|" "$DESKTOP_DIR/antigravity.desktop"
echo "  → Wrote $DESKTOP_DIR/antigravity.desktop"

# ── 4. Register URL scheme ─────────────────────────────────────────────────────
echo "[4/5] Registering antigravity:// URL scheme …"
update-desktop-database "$DESKTOP_DIR"
if command -v xdg-mime >/dev/null 2>&1; then
    xdg-mime default antigravity.desktop x-scheme-handler/antigravity
fi
echo "  → Done"

# ── 5. CLI symlink ─────────────────────────────────────────────────────────────
echo "[5/5] Creating symlink at $BIN_LINK …"
mkdir -p "$(dirname "$BIN_LINK")"
ln -sf "$INSTALL_DIR/antigravity" "$BIN_LINK"
echo "  → $BIN_LINK -> $INSTALL_DIR/antigravity"

echo ""
echo "✅ Antigravity installed successfully!"
echo "   Launch from your app launcher or run: antigravity"
