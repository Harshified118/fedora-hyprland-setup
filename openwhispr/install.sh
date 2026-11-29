#!/usr/bin/env bash
# install.sh — OpenWhispr AppImage native install
# Usage: ./install.sh /path/to/OpenWhispr-*.AppImage
#
# What this does:
#   1. Copies the AppImage to ~/Applications/ and makes it executable
#   2. Installs the icon (bundled in this repo) to the icon theme
#   3. Installs the XDG desktop entries (main + URL handler)
#   4. Installs the Wayland native-rendering fix (open-whispr-flags.conf)
#   5. Installs the Hyprland keybind file
#   6. Prints a snippet to add to hyprland.lua
#   7. Enables a persistent DBus Secret Service (oo7-daemon) for credentials
#
# Tested on: Fedora 45 + Hyprland (Wayland), OpenWhispr v1.12.2

set -euo pipefail

APPIMAGE="${1:-}"
APP_DIR="$HOME/Applications"
ICON_DIR_256="$HOME/.local/share/icons/hicolor/256x256/apps"
DESKTOP_DIR="$HOME/.local/share/applications"
HYPR_DIR="$HOME/.config/hypr"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# ── Validate ──────────────────────────────────────────────────────────────────
if [[ -z "$APPIMAGE" ]]; then
    echo "Usage: $0 /path/to/OpenWhispr-*.AppImage" >&2
    exit 1
fi
if [[ ! -f "$APPIMAGE" ]]; then
    echo "Error: file not found: $APPIMAGE" >&2
    exit 1
fi
# Check FUSE (required by AppImage)
if [[ ! -c /dev/fuse ]]; then
    echo "Error: /dev/fuse not found. Install FUSE: sudo dnf install fuse fuse-libs" >&2
    exit 1
fi
command -v update-desktop-database >/dev/null 2>&1 || { echo "update-desktop-database required: sudo dnf install desktop-file-utils"; exit 1; }

APPIMAGE_FILENAME="$(basename "$APPIMAGE")"
APPIMAGE_DEST="$APP_DIR/$APPIMAGE_FILENAME"

# ── 1. Install AppImage ───────────────────────────────────────────────────────
echo "[1/7] Installing AppImage …"
mkdir -p "$APP_DIR"
if [[ "$(realpath "$APPIMAGE")" != "$(realpath "$APPIMAGE_DEST" 2>/dev/null || echo "")" ]]; then
    cp "$APPIMAGE" "$APPIMAGE_DEST"
fi
chmod +x "$APPIMAGE_DEST"
echo "  → $APPIMAGE_DEST"

# ── 2. Install icon ───────────────────────────────────────────────────────────
echo "[2/7] Installing icon …"
mkdir -p "$ICON_DIR_256"
if [[ -f "$SCRIPT_DIR/open-whispr.png" ]]; then
    cp "$SCRIPT_DIR/open-whispr.png" "$ICON_DIR_256/open-whispr.png"
    chmod 644 "$ICON_DIR_256/open-whispr.png"
    echo "  → $ICON_DIR_256/open-whispr.png"
else
    echo "  ⚠ Icon not found in repo (open-whispr.png). Attempting to extract from AppImage …"
    EXTRACT_TMP="$(mktemp -d)"
    trap 'rm -rf "$EXTRACT_TMP"' EXIT
    cd "$EXTRACT_TMP"
    APPIMAGE_EXTRACT_AND_RUN=1 "$APPIMAGE_DEST" --appimage-extract '*.png' 2>/dev/null || true
    ICON_SRC="$(find "$EXTRACT_TMP/squashfs-root" -name "open-whispr.png" | head -n1)"
    if [[ -n "$ICON_SRC" ]]; then
        cp "$ICON_SRC" "$ICON_DIR_256/open-whispr.png"
        chmod 644 "$ICON_DIR_256/open-whispr.png"
        echo "  → Extracted from AppImage"
    else
        echo "  ⚠ Could not extract icon. Desktop entry will use a default icon."
    fi
    cd -
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" 2>/dev/null || true
fi

# ── 3. Desktop entries ────────────────────────────────────────────────────────
echo "[3/7] Installing desktop entries …"
mkdir -p "$DESKTOP_DIR"

for TEMPLATE in open-whispr.desktop openwhispr-url-handler.desktop; do
    sed "s|__APPIMAGE_PATH__|$APPIMAGE_DEST|g" "$SCRIPT_DIR/$TEMPLATE" \
        > "$DESKTOP_DIR/$TEMPLATE"
    sed -i "s|^Icon=open-whispr$|Icon=$ICON_DIR_256/open-whispr.png|" "$DESKTOP_DIR/$TEMPLATE" 2>/dev/null || true
    echo "  → $DESKTOP_DIR/$TEMPLATE"
done

update-desktop-database "$DESKTOP_DIR"
if command -v xdg-mime >/dev/null 2>&1; then
    xdg-mime default open-whispr.desktop x-scheme-handler/openwhispr
fi

# ── 4. Wayland native-rendering fix ──────────────────────────────────────────
echo "[4/7] Installing Wayland rendering fix …"
cp "$SCRIPT_DIR/open-whispr-flags.conf" "$HOME/.config/open-whispr-flags.conf"
echo "  → ~/.config/open-whispr-flags.conf"

# ── 5. Hyprland keybinds ──────────────────────────────────────────────────────
echo "[5/7] Installing Hyprland keybinds …"
mkdir -p "$HYPR_DIR"
cp "$SCRIPT_DIR/hypr/openwhispr-binds.lua" "$HYPR_DIR/openwhispr-binds.lua"
echo "  → $HYPR_DIR/openwhispr-binds.lua"

# ── 6. Hyprland loader snippet ────────────────────────────────────────────────
LOADER_LINE="pcall(require, \"$HYPR_DIR/openwhispr-binds.lua\")"
echo "[6/7] Checking hyprland.lua for keybind loader …"
if [[ -f "$HYPR_DIR/hyprland.lua" ]]; then
    if grep -qF "openwhispr-binds.lua" "$HYPR_DIR/hyprland.lua"; then
        echo "  → Already present in hyprland.lua, skipping."
    else
        echo "" >> "$HYPR_DIR/hyprland.lua"
        echo "$LOADER_LINE" >> "$HYPR_DIR/hyprland.lua"
        echo "  → Appended loader to hyprland.lua"
    fi
else
    echo "  ⚠ $HYPR_DIR/hyprland.lua not found."
    echo "    Add this line manually to your Hyprland config:"
    echo "    $LOADER_LINE"
fi

# ── 7. Persistent Secret Service (keyring) ───────────────────────────────────
echo "[7/7] Configuring persistent Secret Service (oo7-daemon) …"
if systemctl --user list-unit-files oo7-daemon.service >/dev/null 2>&1 && \
   systemctl --user list-unit-files oo7-daemon.service | grep -q "oo7-daemon.service"; then
    systemctl --user enable --now oo7-daemon.service
    echo "  → oo7-daemon.service enabled and started (org.freedesktop.secrets)"
elif command -v gnome-keyring-daemon >/dev/null 2>&1 || command -v kwalletd6 >/dev/null 2>&1 || command -v kwalletd5 >/dev/null 2>&1; then
    echo "  → Existing keyring daemon detected."
else
    echo "  ⚠ No persistent Secret Service found (oo7-daemon / gnome-keyring / kwallet)."
    echo "    Without one, OpenWhispr falls back to the in-memory kernel keyring"
    echo "    and loses your login & API key on every reboot."
    echo "    Install with: sudo dnf install oo7-daemon oo7-portal && systemctl --user enable --now oo7-daemon.service"
fi

echo ""
echo "✅ OpenWhispr installed successfully!"
echo ""
echo "   Hotkeys:"
echo "   CTRL + Super     → Toggle OpenWhispr window"
echo "   CTRL + SHIFT + Space → Toggle Voice Agent"
echo ""
echo "   ⚠  Reload Hyprland (or log out and back in) for keybinds to take effect."
echo "   ⚠  On fractional-scaled displays (e.g. 1.5x), native Wayland rendering"
echo "      is enabled via ~/.config/open-whispr-flags.conf. See openwhispr/SETUP.md."
