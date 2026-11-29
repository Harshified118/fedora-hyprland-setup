-- OpenWhispr keybinds for Hyprland (Lua config)
-- Loaded from hyprland.lua via:
--   pcall(require, "/home/USER/.config/hypr/openwhispr-binds.lua")
--
-- Uses DBus instead of Electron globalShortcut so it works even when
-- OpenWhispr is running under native Wayland (--ozone-platform=wayland).

-- CTRL + Super: Toggle OpenWhispr window
hl.bind("CTRL + SUPER_L", hl.dsp.exec_cmd("dbus-send --session --type=method_call --dest=com.openwhispr.App /com/openwhispr/App com.openwhispr.App.Toggle"))

-- CTRL + SHIFT + Space: Toggle OpenWhispr Voice Agent
hl.bind("CTRL + SHIFT + SPACE", hl.dsp.exec_cmd("dbus-send --session --type=method_call --dest=com.openwhispr.App /com/openwhispr/App com.openwhispr.App.ToggleVoiceAgent"))
