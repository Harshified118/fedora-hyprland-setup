#!/usr/bin/env bash
set -euo pipefail

# Base raw URL used when antigravity_tui.py is not present alongside launch.sh.
# Override via environment: REPO_RAW_BASE="https://..." bash launch.sh
REPO_RAW_BASE="${REPO_RAW_BASE:-https://raw.githubusercontent.com/Harshified118/fedora-hyprland-setup/main/antigravity}"
REPO_RAW_BASE="${REPO_RAW_BASE%/}"

TUI_FILENAME="antigravity_tui.py"
TMP_DIR=""

err() {
  printf 'Error: %s\n' "$*" >&2
}

cleanup() {
  if [ -n "${TMP_DIR:-}" ] && [ -d "${TMP_DIR}" ]; then
    rm -rf -- "${TMP_DIR}"
  fi
}
trap cleanup EXIT INT TERM

# Preflight: python3 is required in both local and remote modes.
if ! command -v python3 >/dev/null 2>&1; then
  err "python3 is required to run Antigravity TUI installer, but it was not found in PATH."
  err "Install Python 3 (e.g., 'sudo dnf install python3' on Fedora) and try again."
  exit 1
fi

# Determine script directory safely (BASH_SOURCE[0] may be empty under 'curl | bash').
SCRIPT_DIR=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -e "${BASH_SOURCE[0]}" ]; then
  SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" 2>/dev/null && pwd || true)"
fi

# Reconnect stdin to /dev/tty when piped (e.g. 'curl -fsSL ... | bash')
# so curses interactive keyboard input works properly.
attach_tty() {
  if [ ! -t 0 ] && [ -r /dev/tty ]; then
    exec < /dev/tty 2>/dev/null || true
  fi
}

if [ -n "${SCRIPT_DIR}" ] && [ -f "${SCRIPT_DIR}/${TUI_FILENAME}" ]; then
  # Local mode: run antigravity_tui.py directly from the same directory.
  attach_tty
  exec python3 "${SCRIPT_DIR}/${TUI_FILENAME}" "$@"
else
  # One-command remote mode: fetch antigravity_tui.py into a temporary directory.
  TUI_URL="${REPO_RAW_BASE}/${TUI_FILENAME}"
  TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/antigravity-tui.XXXXXX")"
  TARGET_SCRIPT="${TMP_DIR}/${TUI_FILENAME}"

  if command -v curl >/dev/null 2>&1; then
    if ! curl -fsSL "${TUI_URL}" -o "${TARGET_SCRIPT}"; then
      err "Failed to download ${TUI_FILENAME} from: ${TUI_URL}"
      err "Check your network connection or set REPO_RAW_BASE to a valid mirror."
      exit 1
    fi
  elif command -v wget >/dev/null 2>&1; then
    if ! wget -qO "${TARGET_SCRIPT}" "${TUI_URL}"; then
      err "Failed to download ${TUI_FILENAME} from: ${TUI_URL}"
      err "Check your network connection or set REPO_RAW_BASE to a valid mirror."
      exit 1
    fi
  else
    err "Remote mode requires 'curl' or 'wget' to fetch ${TUI_FILENAME}, but neither was found in PATH."
    err "Install curl (e.g., 'sudo dnf install curl') or download ${TUI_FILENAME} alongside launch.sh."
    exit 1
  fi

  attach_tty
  python3 "${TARGET_SCRIPT}" "$@"
fi
