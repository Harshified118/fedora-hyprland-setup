# Fedora + Hyprland Native App Setup

Replicable setup scripts for installing **Antigravity** (Google Agentic Desktop App) and **OpenWhispr** (AI dictation) as native apps on Fedora Linux + Hyprland / Wayland.

Tested on: **Fedora 45 Workstation**, **Hyprland (DMS/DankMaterialShell)**, **Wayland**, `x86_64`.

---

## Antigravity (v2.36.0) — One-Command TUI Installer

**What it is:** Google's Agentic Desktop Application (Electron-based).

### Quick Install

Run this single command in your terminal to launch the interactive TUI installer:

```bash
curl -fsSL https://raw.githubusercontent.com/Harshified118/fedora-hyprland-setup/main/antigravity/launch.sh | bash
```

*(If you already cloned this repo, run `./antigravity/launch.sh` locally, or use `./antigravity/install.sh /path/to/Antigravity.tar.gz` for the plain bash installer.)*

### How the Workflow Works

1. **Bootstrap (`antigravity/launch.sh`):**
   - Checks for `python3` and `curl`/`wget`.
   - Downloads `antigravity_tui.py` into a temporary directory (automatically cleaned up on exit) when run via `curl | bash`, or uses the local copy if run from a cloned repo.
   - Reattaches `/dev/tty` to stdin so keyboard navigation works interactively even when piped from `curl | bash`.
2. **Screen 1 — Welcome & System Preflight (`antigravity_tui.py`):**
   - Checks required and optional tools (`python3`, `tar`, `update-desktop-database`, `gtk-update-icon-cache`, `xdg-mime`, `desktop-file-validate`, `curl`/`wget`), existing `~/Applications/Antigravity` installs, `~/.local/bin` in `PATH`, and Wayland environment variables.
3. **Screen 2 — Source Selection:**
   - Automatically scans `~/Downloads` and the current directory for `Antigravity*.tar.gz`, or lets you enter a custom file path or download URL.
4. **Screen 3 — Install Options:**
   - Lets you toggle each step with `Space`:
     - Extract Antigravity to `~/Applications/Antigravity`
     - Extract the 512×512 icon from `resources/app.asar`
     - Install & validate the XDG desktop entry (`~/.local/share/applications/antigravity.desktop`)
     - Register the `antigravity://` URL scheme (`xdg-mime`)
     - Create the `~/.local/bin/antigravity` CLI symlink
     - Patch `~/.config/Antigravity/bin/agy-node` if present
5. **Screen 4 & 5 — Live Install & Summary:**
   - Executes each selected step with a live progress bar, status badges (`OK`/`WARN`/`FAIL`), scrollable logs, and a final summary of installed paths and launch commands.

For manual step-by-step details, see [`antigravity/SETUP.md`](antigravity/SETUP.md).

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

## Repository Structure

```
.
├── README.md
├── antigravity/
│   ├── launch.sh               # One-command TUI bootstrapper (local or curl | bash)
│   ├── antigravity_tui.py      # Interactive Python curses TUI installer
│   ├── install.sh              # Non-interactive bash install script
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

## Requirements

| Package | Purpose |
|---|---|
| `fuse` + `fuse-libs` | AppImage mounting (OpenWhispr) |
| `python3` | TUI installer & icon extraction from `.asar` (Antigravity) |
| `gtk-update-icon-cache` | Icon cache refresh (part of `gtk3` / `gtk-update-icon-cache`) |
| `update-desktop-database` | Launcher database refresh (part of `desktop-file-utils`) |
| `xdg-utils` | URL scheme registration |
| `oo7-daemon` + `oo7-portal` | Persistent DBus Secret Service (keeps OpenWhispr login & API keys across reboots) |

Install them all at once:
```bash
sudo dnf install fuse fuse-libs python3 gtk3 desktop-file-utils xdg-utils oo7-daemon oo7-portal
```
