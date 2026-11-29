# Antigravity Setup Notes — Fedora 45 + Hyprland / Wayland

> Detailed companion to `install.sh`. Read this if you want to understand every step or replicate it manually.

## What Was Installed

| Item | Path |
|------|------|
| Main binary | `~/Applications/Antigravity/antigravity` |
| CLI symlink | `~/.local/bin/antigravity` |
| Icon (512×512 PNG) | `~/.local/share/icons/hicolor/512x512/apps/antigravity.png` |
| Desktop entry | `~/.local/share/applications/antigravity.desktop` |
| User data/config | `~/.config/Antigravity/` |
| Internal node wrapper | `~/.config/Antigravity/bin/agy-node` |

## 1. Installing the App

The `.tar.gz` from [antigravity.google](https://antigravity.google) contains a folder called `Antigravity-x64/`. Move it to a permanent location (not `~/Downloads`), because all desktop entries and internal wrappers reference the binary by absolute path.

```bash
tar -xzf Antigravity.tar.gz
mv Antigravity-x64 ~/Applications/Antigravity
chmod +x ~/Applications/Antigravity/antigravity
```

If Antigravity was already launched once and created `~/.config/Antigravity/bin/agy-node`, update it to point to the new path:

```sh
#!/bin/sh
ELECTRON_RUN_AS_NODE=1 exec '/home/$USER/Applications/Antigravity/antigravity' "$@"
```

## 2. Extracting the Icon

The `.tar.gz` does not include a standalone icon file. The icon (`icon.png`, 512×512) lives inside the Electron `app.asar` archive at `resources/app.asar`. Parse and extract it with Python:

```bash
mkdir -p ~/.local/share/icons/hicolor/512x512/apps
python3 -c '
import struct, json, os
p = os.path.expanduser("~/Applications/Antigravity/resources/app.asar")
with open(p, "rb") as f:
    sizes = struct.unpack("<4I", f.read(16))
    header = json.loads(f.read(sizes[3]).decode("utf-8"))
    base_offset = 8 + sizes[1]
    node = header["files"]["icon.png"]
    f.seek(base_offset + int(node["offset"]))
    data = f.read(node["size"])
out = os.path.expanduser("~/.local/share/icons/hicolor/512x512/apps/antigravity.png")
open(out, "wb").write(data)
'
chmod 644 ~/.local/share/icons/hicolor/512x512/apps/antigravity.png
gtk-update-icon-cache -f -t ~/.local/share/icons/hicolor
```

## 3. Desktop Entry

`~/.local/share/applications/antigravity.desktop`:

```ini
[Desktop Entry]
Name=Antigravity
Comment=Antigravity - Agentic Desktop Application
GenericName=AI Development Platform
Exec=/home/USER/Applications/Antigravity/antigravity %U
Icon=/home/USER/.local/share/icons/hicolor/512x512/apps/antigravity.png
Terminal=false
Type=Application
Categories=Development;IDE;
Keywords=AI;Agent;Antigravity;Google;IDE;
StartupNotify=true
StartupWMClass=antigravity
MimeType=x-scheme-handler/antigravity;
X-Desktop-File-Install-Version=0.27
```

Key choices:
- **`%U`** — passes URL arguments so `antigravity://` deep links and OAuth callbacks work.
- **Absolute `Icon=` path** — avoids icon resolution failures in some Wayland launchers.
- **`Categories=Development;IDE;`** — single main category to avoid duplicate entries.
- **`StartupWMClass=antigravity`** — matches the Electron app's internal name from `package.json`.
- **`MimeType=x-scheme-handler/antigravity;`** — registers the OAuth/deep-link URL scheme.

Register and validate:

```bash
update-desktop-database ~/.local/share/applications
xdg-mime default antigravity.desktop x-scheme-handler/antigravity
desktop-file-validate ~/.local/share/applications/antigravity.desktop
```

## 4. CLI Symlink

```bash
ln -sf ~/Applications/Antigravity/antigravity ~/.local/bin/antigravity
```

This does **not** conflict with the separate Antigravity CLI binary (`agy`) in `~/.local/bin/agy`.

## 5. Wayland Notes

- Your Hyprland session exports `ELECTRON_OZONE_PLATFORM_HINT=auto`, `XDG_SESSION_TYPE=wayland`, and `WAYLAND_DISPLAY=wayland-1`, so Electron uses native Wayland automatically — no extra flags needed.
- Fedora 45 has `max_user_namespaces=30193`, so Electron's sandbox works without `--no-sandbox`.
