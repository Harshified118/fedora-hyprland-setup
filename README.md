# Fedora + Hyprland Native App Setup

Replicable setup scripts for installing **Antigravity** (Google Agentic Desktop App) and **OpenWhispr** (AI dictation) as native apps on Fedora Linux + Hyprland / Wayland.

Tested on: **Fedora 45 Workstation**, **Hyprland (DMS/DankMaterialShell)**, **Wayland**, `x86_64`.

---

## Repository Structure

```
.
├── README.md
├── antigravity/
│   ├── install.sh              # Full install script for Antigravity
│   ├── antigravity.desktop     # XDG desktop entry
│   └── SETUP.md                # Detailed setup notes
└── openwhispr/
    ├── install.sh              # Full install script for OpenWhispr
    ├── open-whispr.desktop     # XDG desktop entry (main)
    ├── openwhispr-url-handler.desktop  # URL scheme handler
    ├── open-whispr-flags.conf  # Wayland fix (native rendering)
    ├── hypr/
    │   └── openwhispr-binds.lua  # Hyprland keybinds
    └── SETUP.md                # Detailed setup notes
```

---

## Antigravity (v2.36.0)

**What it is:** Google's Agentic Desktop Application (Electron-based).  
**Download:** Get the `.tar.gz` from [antigravity.google](https://antigravity.google).

```bash
cd antigravity/
chmod +x install.sh
./install.sh /path/to/Antigravity.tar.gz
```

See [`antigravity/SETUP.md`](antigravity/SETUP.md) for full details.

---

## OpenWhispr (v1.12.2)

**What it is:** AI-powered desktop dictation using whisper.cpp.  
**Download:** Get the `.AppImage` from [openwhispr.com](https://openwhispr.com) or its GitHub releases.

```bash
cd openwhispr/
chmod +x install.sh
./install.sh /path/to/OpenWhispr-1.12.2-linux-x86_64.AppImage
```

See [`openwhispr/SETUP.md`](openwhispr/SETUP.md) for full details including the Wayland native rendering fix and Hyprland keybinds.

---

## Requirements

| Package | Purpose |
|---|---|
| `fuse` + `fuse-libs` | AppImage mounting (OpenWhispr) |
| `python3` | Icon extraction from `.asar` (Antigravity) |
| `gtk-update-icon-cache` | Icon cache refresh (part of `gtk3` / `gtk-update-icon-cache`) |
| `update-desktop-database` | Launcher database refresh (part of `desktop-file-utils`) |
| `xdg-utils` | URL scheme registration |
| `oo7-daemon` + `oo7-portal` | Persistent DBus Secret Service (keeps OpenWhispr login & API keys across reboots) |

Install them all at once:
```bash
sudo dnf install fuse fuse-libs python3 gtk3 desktop-file-utils xdg-utils oo7-daemon oo7-portal
```
