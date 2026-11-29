# OpenWhispr Setup Notes — Fedora 45 + Hyprland / Wayland

> Detailed companion to `install.sh`. Read this for a complete understanding of every step, including the Wayland native-rendering fix.

## What Was Installed

| Item | Path |
|------|------|
| AppImage | `~/Applications/OpenWhispr-1.12.2-linux-x86_64.AppImage` |
| Icon (256×256 PNG) | `~/.local/share/icons/hicolor/256x256/apps/open-whispr.png` |
| Desktop entry | `~/.local/share/applications/open-whispr.desktop` |
| URL handler desktop entry | `~/.local/share/applications/openwhispr-url-handler.desktop` |
| Wayland fix config | `~/.config/open-whispr-flags.conf` |
| Hyprland keybinds | `~/.config/hypr/openwhispr-binds.lua` |
| App data/config | `~/.config/open-whispr/` |

## 1. FUSE Support

OpenWhispr is distributed as an AppImage which mounts via FUSE at runtime. Install FUSE packages:

```bash
sudo dnf install fuse fuse-libs
```

Verify `/dev/fuse` exists. Without it the AppImage will fail to mount and fall back to extracting to `/tmp` on every launch (`APPIMAGE_EXTRACT_AND_RUN=1`). The desktop entry does **not** set this env var — FUSE mounts directly.

## 2. Desktop Entry

`~/.local/share/applications/open-whispr.desktop`:

```ini
[Desktop Entry]
Name=OpenWhispr
Comment=A desktop dictation application using whisper.cpp for speech-to-text transcription
Exec=/home/USER/Applications/OpenWhispr-1.12.2-linux-x86_64.AppImage --no-sandbox %U
Icon=/home/USER/.local/share/icons/hicolor/256x256/apps/open-whispr.png
Terminal=false
Type=Application
Categories=Utility;
StartupWMClass=OpenWhispr
MimeType=x-scheme-handler/openwhispr;
X-AppImage-Version=1.12.2
```

`~/.local/share/applications/openwhispr-url-handler.desktop` (hidden entry for URL scheme):

```ini
[Desktop Entry]
Type=Application
Name=OpenWhispr
Exec=/home/USER/Applications/OpenWhispr-1.12.2-linux-x86_64.AppImage %U
Terminal=false
NoDisplay=true
MimeType=x-scheme-handler/openwhispr;
```

Register:

```bash
update-desktop-database ~/.local/share/applications
xdg-mime default open-whispr.desktop x-scheme-handler/openwhispr
```

## 3. Hyprland Global Hotkey (DBus)

OpenWhispr supports toggling via DBus, which works without Electron `globalShortcut` and therefore works even under native Wayland.

**`~/.config/hypr/openwhispr-binds.lua`:**

```lua
hl.bind("CTRL + SUPER_L", hl.dsp.exec_cmd("dbus-send --session --type=method_call --dest=com.openwhispr.App /com/openwhispr/App com.openwhispr.App.Toggle"))
hl.bind("CTRL + SHIFT + SPACE", hl.dsp.exec_cmd("dbus-send --session --type=method_call --dest=com.openwhispr.App /com/openwhispr/App com.openwhispr.App.ToggleVoiceAgent"))
```

Add this to `~/.config/hypr/hyprland.lua`:

```lua
pcall(require, "/home/USER/.config/hypr/openwhispr-binds.lua")
```

> `pcall` means Hyprland silently ignores a missing file — no crash on other systems.

## 4. Fixing Blurry Text on Fractional Scaling

### Root Cause

On a `1920×1080` display at Hyprland `scale: 1.5`, OpenWhispr renders blurry because:

1. OpenWhispr's internal AppImage wrapper script (`open-whispr`) explicitly appends `--ozone-platform=x11` whenever `XDG_SESSION_TYPE=wayland`.
2. This forces Electron into XWayland, which renders at logical `1×` and gets upscaled to `1.5×` by Hyprland, producing blurry text.
3. Even though `ELECTRON_OZONE_PLATFORM_HINT=auto` is in the environment, the forced flag overrides it.

### Fix

OpenWhispr's launcher also reads `~/.config/open-whispr-flags.conf` and appends its lines **after** `--ozone-platform=x11`. Because Chromium processes command-line flags left-to-right and the internal `shouldForceXWayland()` helper skips relaunching when `--ozone-platform=` is already in `argv`, appending `--ozone-platform=wayland` overrides the forced x11 flag:

**`~/.config/open-whispr-flags.conf`:**

```
--ozone-platform=wayland
```

### Restarting OpenWhispr

A full process restart is required (not just closing the window — OpenWhispr stays in the system tray):

```bash
pkill -f open-whispr
# Then re-launch from your app launcher
```

Verify native Wayland is active:

```bash
# Should show --ozone-platform=wayland
ps aux | grep open-whispr

# Should show xwayland: 0
hyprctl clients | grep -A5 "open-whispr"
```

### Caveats & Alternative

- **With native Wayland**: OpenWhispr's `globalShortcut` doesn't work (requires XWayland). Use the Hyprland DBus keybinds above instead.
- **Alternative (keep XWayland, still crisp)**: Remove `--ozone-platform=wayland` from the flags file and add `--force-device-scale-factor=1.5` instead. Also enable in `hyprland.lua`:
  ```lua
  xwayland = { force_zero_scaling = true }
  ```
  Note: `force_zero_scaling` applies to **all** XWayland apps globally.

## 5. Persistent Login & API Key Storage (Secret Service / Keyring)

### Root Cause

OpenWhispr encrypts your login token (`~/.config/open-whispr/auth-token.bin`) and API keys (`~/.config/open-whispr/secure-keys/*.enc`) with AES-256-GCM using a random master key stored via `@napi-rs/keyring`.

If no persistent DBus Secret Service (`org.freedesktop.secrets`) is running on your session:

1. `@napi-rs/keyring` silently falls back to `linux-keyutils-keyring-store` (the Linux kernel's **in-memory** keyring, visible in `/proc/keys` as `keyring:secrets-master-key@OpenWhispr`).
2. Kernel keyrings live only in RAM and are wiped on every reboot.
3. On the next boot, OpenWhispr generates a new master key, cannot decrypt the existing files on disk, and requires you to log in and re-enter your API key again.

### Fix

Install and enable Fedora's `oo7-daemon` (and `oo7-portal` for unlock prompts):

```bash
sudo dnf install oo7-daemon oo7-portal
systemctl --user enable --now oo7-daemon.service
```

Verify `org.freedesktop.secrets` is active on DBus:

```bash
busctl --user list | grep org.freedesktop.secrets
```

If OpenWhispr was already running before enabling `oo7-daemon`, quit it completely (`pkill -f open-whispr`), relaunch it, and log in / add your API key once more so it is saved to `oo7-daemon` on disk.

### Optional: Auto-Unlock on Boot (for `greetd` Auto-Login)

If your display manager uses auto-login without passing your password to PAM, `oo7-daemon` starts with the `login` collection locked and `oo7-portal` will prompt once per boot. To unlock it automatically on boot without a prompt (requires `systemd >= 258`), encrypt your keyring password into systemd's user credstore:

```bash
mkdir -p ~/.config/credstore.encrypted
systemd-ask-password -n | systemd-creds encrypt --user --name=oo7.keyring-encryption-password - ~/.config/credstore.encrypted/oo7.keyring-encryption-password
```
