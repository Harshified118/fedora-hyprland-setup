#!/usr/bin/env python3
"""Antigravity Linux TUI Installer.

Zero-dependency Python 3 standard-library curses installer for Antigravity
on Linux desktops (tarball extraction, ASAR 512x512 icon extraction, XDG
desktop entry + validation, antigravity:// URL scheme registration, CLI
symlink, and agy-node patching).
"""

from __future__ import annotations

import argparse
import curses
import datetime
import json
import locale
import os
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple


APP_NAME = "Antigravity"
APP_VERSION_TITLE = "Antigravity Linux Installer"
DEFAULT_INSTALL_DIR = Path.home() / "Applications" / "Antigravity"
DEFAULT_ICON_PATH = (
    Path.home() / ".local" / "share" / "icons" / "hicolor" / "512x512" / "apps" / "antigravity.png"
)
DEFAULT_DESKTOP_PATH = (
    Path.home() / ".local" / "share" / "applications" / "antigravity.desktop"
)
DEFAULT_BIN_LINK = Path.home() / ".local" / "bin" / "antigravity"
DEFAULT_AGY_NODE_PATH = Path.home() / ".config" / "Antigravity" / "bin" / "agy-node"


def supports_utf8() -> bool:
    """Return True if stdout encoding supports UTF-8 box-drawing glyphs."""
    enc = (sys.stdout.encoding or locale.getpreferredencoding(False) or "").lower()
    return "utf" in enc


@dataclass
class PreflightItem:
    """Result of a single preflight environment check."""

    key: str
    label: str
    category: str  # "required" | "optional" | "system" | "env"
    status: str  # "OK" | "WARN" | "MISS" | "INFO"
    detail: str
    value: Optional[str] = None

    def to_dict(self) -> Dict[str, Optional[str]]:
        return {
            "key": self.key,
            "label": self.label,
            "category": self.category,
            "status": self.status,
            "detail": self.detail,
            "value": self.value,
        }


@dataclass
class TarballCandidate:
    """Discovered or user-provided tarball source."""

    label: str
    path: Optional[Path] = None
    url: Optional[str] = None
    size_bytes: Optional[int] = None
    mtime: Optional[float] = None
    source_tag: str = "local"  # "cli" | "downloads" | "cwd" | "custom" | "url"


@dataclass
class InstallOption:
    """Selectable installation option."""

    key: str
    label: str
    description: str
    enabled: bool = True


@dataclass
class StepProgress:
    """Runtime execution state for an install step."""

    key: str
    label: str
    enabled: bool
    status: str = "WAIT"  # WAIT | RUN | OK | WARN | FAIL | SKIP
    message: str = ""


def format_bytes(num_bytes: Optional[int]) -> str:
    """Format byte count into human-readable units."""
    if num_bytes is None:
        return "unknown size"
    val = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if val < 1024.0 or unit == "GB":
            return f"{val:.1f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024.0
    return f"{num_bytes} B"


def path_in_env_path(target_dir: Path) -> bool:
    """Check whether target_dir (or its resolved equivalent) is in PATH."""
    raw_path = os.environ.get("PATH", "")
    if not raw_path:
        return False
    try:
        resolved_target = target_dir.expanduser().resolve()
    except OSError:
        resolved_target = target_dir.expanduser()

    for entry in raw_path.split(os.pathsep):
        if not entry:
            continue
        p = Path(entry).expanduser()
        try:
            if p.resolve() == resolved_target:
                return True
        except OSError:
            if str(p) == str(target_dir.expanduser()):
                return True
    return False


def run_preflight_checks(
    install_dir: Path = DEFAULT_INSTALL_DIR,
    agy_node_path: Path = DEFAULT_AGY_NODE_PATH,
    local_bin_dir: Path = DEFAULT_BIN_LINK.parent,
) -> List[PreflightItem]:
    """Run all system, tool, path, and environment preflight checks."""
    items: List[PreflightItem] = []

    # Required tools
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    py_bin = shutil.which("python3") or sys.executable
    items.append(
        PreflightItem(
            key="python3",
            label="python3",
            category="required",
            status="OK",
            detail=f"Python {py_ver} ({py_bin})",
            value=py_ver,
        )
    )

    tar_bin = shutil.which("tar")
    items.append(
        PreflightItem(
            key="tar",
            label="tar",
            category="required",
            status="OK" if tar_bin else "WARN",
            detail=tar_bin if tar_bin else "Not found (will use stdlib tarfile fallback)",
            value=tar_bin,
        )
    )

    # Optional desktop integration tools
    optional_tools = [
        ("update-desktop-database", "Updates desktop entry MIME cache"),
        ("gtk-update-icon-cache", "Refreshes hicolor icon theme cache"),
        ("xdg-mime", "Registers antigravity:// URL scheme handler"),
        ("desktop-file-validate", "Validates generated .desktop file"),
    ]
    for tool, purpose in optional_tools:
        found = shutil.which(tool)
        items.append(
            PreflightItem(
                key=tool,
                label=tool,
                category="optional",
                status="OK" if found else "WARN",
                detail=found if found else f"Missing ({purpose})",
                value=found,
            )
        )

    # curl / wget check
    curl_bin = shutil.which("curl")
    wget_bin = shutil.which("wget")
    if curl_bin or wget_bin:
        found_list = [x for x in (curl_bin, wget_bin) if x]
        items.append(
            PreflightItem(
                key="curl_wget",
                label="curl / wget",
                category="optional",
                status="OK",
                detail=", ".join(found_list),
                value=found_list[0],
            )
        )
    else:
        items.append(
            PreflightItem(
                key="curl_wget",
                label="curl / wget",
                category="optional",
                status="INFO",
                detail="Neither installed (stdlib urllib.request available)",
                value=None,
            )
        )

    # Existing installation check
    if install_dir.exists():
        ver_file = install_dir / "version"
        ver_str = ""
        if ver_file.is_file():
            try:
                ver_str = ver_file.read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                ver_str = ""
        exe_exists = (install_dir / "antigravity").exists()
        detail = f"Found at {install_dir}"
        if ver_str:
            detail += f" (version: {ver_str})"
        if not exe_exists:
            detail += " [binary missing]"
        items.append(
            PreflightItem(
                key="existing_install",
                label=str(install_dir),
                category="system",
                status="INFO",
                detail=detail,
                value=ver_str or str(install_dir),
            )
        )
    else:
        items.append(
            PreflightItem(
                key="existing_install",
                label=str(install_dir),
                category="system",
                status="INFO",
                detail="Not installed yet (fresh install)",
                value=None,
            )
        )

    # agy-node check
    if agy_node_path.exists() or agy_node_path.is_symlink():
        is_broken = agy_node_path.is_symlink() and not agy_node_path.exists()
        status = "WARN" if is_broken else "INFO"
        detail = f"Broken symlink at {agy_node_path}" if is_broken else f"Present at {agy_node_path}"
        items.append(
            PreflightItem(
                key="agy_node",
                label=str(agy_node_path),
                category="system",
                status=status,
                detail=detail,
                value=str(agy_node_path),
            )
        )
    else:
        items.append(
            PreflightItem(
                key="agy_node",
                label=str(agy_node_path),
                category="system",
                status="INFO",
                detail="Not present (patch step will skip cleanly)",
                value=None,
            )
        )

    # ~/.local/bin in PATH
    in_path = path_in_env_path(local_bin_dir)
    items.append(
        PreflightItem(
            key="local_bin_in_path",
            label="~/.local/bin in PATH",
            category="env",
            status="OK" if in_path else "WARN",
            detail=(
                f"{local_bin_dir} is in PATH"
                if in_path
                else f"{local_bin_dir} is NOT in PATH"
            ),
            value="true" if in_path else "false",
        )
    )

    # Wayland environment
    session_type = os.environ.get("XDG_SESSION_TYPE", "").strip()
    ozone_hint = os.environ.get("ELECTRON_OZONE_PLATFORM_HINT", "").strip()
    if session_type.lower() == "wayland":
        if ozone_hint:
            wl_status = "OK"
            wl_detail = (
                f"XDG_SESSION_TYPE={session_type}, "
                f"ELECTRON_OZONE_PLATFORM_HINT={ozone_hint}"
            )
        else:
            wl_status = "WARN"
            wl_detail = (
                f"XDG_SESSION_TYPE={session_type}, "
                "ELECTRON_OZONE_PLATFORM_HINT is unset (consider 'auto' or 'wayland')"
            )
    else:
        wl_status = "INFO"
        wl_detail = (
            f"XDG_SESSION_TYPE={session_type or 'unset'}, "
            f"ELECTRON_OZONE_PLATFORM_HINT={ozone_hint or 'unset'}"
        )

    items.append(
        PreflightItem(
            key="wayland_env",
            label="Wayland / Ozone Env",
            category="env",
            status=wl_status,
            detail=wl_detail,
            value=json.dumps(
                {
                    "XDG_SESSION_TYPE": session_type or None,
                    "ELECTRON_OZONE_PLATFORM_HINT": ozone_hint or None,
                }
            ),
        )
    )

    return items


def build_preflight_report(items: List[PreflightItem]) -> Dict[str, object]:
    """Build structured JSON-serializable report from preflight items."""
    counts = {"OK": 0, "WARN": 0, "MISS": 0, "INFO": 0}
    for item in items:
        counts[item.status] = counts.get(item.status, 0) + 1
    tarballs = scan_tarballs()
    return {
        "app": APP_NAME,
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "ready": counts["MISS"] == 0,
        "summary": counts,
        "checks": [item.to_dict() for item in items],
        "discovered_tarballs": [
            {
                "path": str(t.path),
                "size_bytes": t.size_bytes,
                "source": t.source_tag,
            }
            for t in tarballs
            if t.path is not None
        ],
    }


def scan_tarballs(cli_tarball: Optional[Path] = None) -> List[TarballCandidate]:
    """Scan ~/Downloads and current working directory for Antigravity*.tar.gz."""
    candidates: List[TarballCandidate] = []
    seen_paths: set = set()

    def add_candidate(path: Path, tag: str) -> None:
        try:
            resolved = path.expanduser().resolve()
        except OSError:
            resolved = path.expanduser()
        if resolved in seen_paths:
            return
        seen_paths.add(resolved)
        size = None
        mtime = None
        try:
            st = resolved.stat()
            size = st.st_size
            mtime = st.st_mtime
        except OSError:
            pass
        candidates.append(
            TarballCandidate(
                label=f"{resolved.name} ({format_bytes(size)}) [{tag}]",
                path=resolved,
                size_bytes=size,
                mtime=mtime,
                source_tag=tag,
            )
        )

    if cli_tarball is not None:
        add_candidate(cli_tarball, "cli")

    search_dirs: List[Tuple[Path, str]] = [
        (Path.home() / "Downloads", "downloads"),
        (Path.cwd(), "cwd"),
    ]
    found_files: List[Tuple[float, Path, str]] = []
    for directory, tag in search_dirs:
        if not directory.is_dir():
            continue
        try:
            for entry in directory.glob("Antigravity*.tar.gz"):
                if entry.is_file():
                    try:
                        mtime = entry.stat().st_mtime
                    except OSError:
                        mtime = 0.0
                    found_files.append((mtime, entry, tag))
        except OSError:
            continue

    found_files.sort(key=lambda item: item[0], reverse=True)
    for _, entry, tag in found_files:
        add_candidate(entry, tag)

    return candidates


def validate_tarball_file(path: Path) -> Tuple[bool, str]:
    """Verify that a local tarball path exists and looks like a readable gzip/tar archive."""
    p = path.expanduser()
    if not p.exists():
        return False, f"File does not exist: {p}"
    if not p.is_file():
        return False, f"Path is not a file: {p}"
    try:
        with p.open("rb") as fh:
            magic = fh.read(2)
        if magic != b"\x1f\x8b" and not tarfile.is_tarfile(p):
            return False, f"Not a valid gzip/tar archive: {p.name}"
    except OSError as exc:
        return False, f"Cannot read {p}: {exc}"
    return True, f"Valid archive: {p}"


def download_tarball(
    url: str,
    dest_dir: Path,
    progress_cb: Optional[Callable[[int, Optional[int]], None]] = None,
) -> Path:
    """Download tarball from URL into dest_dir using urllib.request."""
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise ValueError("URL must begin with http:// or https://")

    filename = Path(parsed.path).name or "Antigravity.tar.gz"
    if not filename.endswith(".tar.gz") and not filename.endswith(".tgz"):
        filename += ".tar.gz"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_path = dest_dir / filename
    part_path = dest_dir / f"{filename}.part"

    req = urllib.request.Request(
        url.strip(),
        headers={"User-Agent": "Antigravity-TUI-Installer/1.0"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        total_header = resp.headers.get("Content-Length")
        total_bytes = int(total_header) if total_header and total_header.isdigit() else None
        downloaded = 0
        with part_path.open("wb") as out:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                out.write(chunk)
                downloaded += len(chunk)
                if progress_cb is not None:
                    progress_cb(downloaded, total_bytes)

    part_path.replace(dest_path)
    return dest_path


def _find_asar_entry(
    node: Dict[str, object],
    target_name: str,
    rel_parts: Optional[List[str]] = None,
) -> List[Tuple[str, Dict[str, object]]]:
    """Recursively search an ASAR header 'files' tree for matching filenames."""
    if rel_parts is None:
        rel_parts = []
    matches: List[Tuple[str, Dict[str, object]]] = []
    files = node.get("files")
    if not isinstance(files, dict):
        return matches

    for name, child in files.items():
        if not isinstance(child, dict):
            continue
        current_parts = [*rel_parts, name]
        if "files" in child:
            matches.extend(_find_asar_entry(child, target_name, current_parts))
        elif name.lower() == target_name.lower():
            matches.append(("/".join(current_parts), child))
    return matches


def extract_icon_from_asar(asar_path: Path, dest_icon_path: Path) -> Tuple[str, str]:
    """Extract icon.png from Electron app.asar using recursive header search.

    Returns (internal_rel_path, status_detail).
    """
    if not asar_path.is_file():
        raise FileNotFoundError(f"ASAR archive not found: {asar_path}")

    with asar_path.open("rb") as fh:
        hdr = fh.read(16)
        if len(hdr) < 16:
            raise ValueError(f"Invalid ASAR header (too short): {asar_path}")
        _, header_size, _, json_len = struct.unpack("<4I", hdr)
        if json_len <= 0 or json_len > 64 * 1024 * 1024:
            raise ValueError(f"Unexpected ASAR header JSON length: {json_len}")

        header_bytes = fh.read(json_len)
        if len(header_bytes) < json_len:
            raise ValueError("Truncated ASAR header JSON")
        tree = json.loads(header_bytes.decode("utf-8"))

        matches = _find_asar_entry(tree, "icon.png")
        if not matches:
            # Fallback: any png containing 'icon' in name
            def _find_any_icon(node: Dict[str, object], parts: List[str]) -> List[Tuple[str, Dict[str, object]]]:
                out: List[Tuple[str, Dict[str, object]]] = []
                files = node.get("files")
                if not isinstance(files, dict):
                    return out
                for k, v in files.items():
                    if not isinstance(v, dict):
                        continue
                    nxt = [*parts, k]
                    if "files" in v:
                        out.extend(_find_any_icon(v, nxt))
                    elif "icon" in k.lower() and k.lower().endswith(".png"):
                        out.append(("/".join(nxt), v))
                return out

            matches = _find_any_icon(tree, [])

        if not matches:
            raise FileNotFoundError("No icon.png found inside app.asar header tree")

        # Prefer shallowest / exact 'icon.png' match
        matches.sort(key=lambda item: (item[0].count("/"), len(item[0])))
        rel_path, meta = matches[0]

        if meta.get("unpacked"):
            unpacked_file = asar_path.parent / "app.asar.unpacked" / rel_path
            if not unpacked_file.is_file():
                raise FileNotFoundError(f"Unpacked icon missing: {unpacked_file}")
            icon_bytes = unpacked_file.read_bytes()
        else:
            offset_raw = meta.get("offset")
            size_raw = meta.get("size")
            if offset_raw is None or size_raw is None:
                raise ValueError(f"Malformed ASAR entry metadata for {rel_path}")
            data_start = 8 + header_size
            fh.seek(data_start + int(offset_raw))
            icon_bytes = fh.read(int(size_raw))
            if len(icon_bytes) != int(size_raw):
                raise ValueError(f"Incomplete icon read from ASAR for {rel_path}")

    dest_icon_path.parent.mkdir(parents=True, exist_ok=True)
    dest_icon_path.write_bytes(icon_bytes)
    return rel_path, f"Extracted {rel_path} ({format_bytes(len(icon_bytes))}) -> {dest_icon_path}"


def _resolve_extracted_root(staging_dir: Path) -> Path:
    """Locate the root Antigravity application folder inside a staging extraction dir."""
    if (staging_dir / "antigravity").exists() or (staging_dir / "resources").is_dir():
        return staging_dir
    subdirs = [p for p in staging_dir.iterdir() if p.is_dir()]
    if len(subdirs) == 1:
        return subdirs[0]
    for candidate in subdirs:
        if (candidate / "antigravity").exists() or (candidate / "resources").is_dir():
            return candidate
    return staging_dir


def _run_cmd(cmd: List[str]) -> Tuple[int, str]:
    """Run subprocess capturing combined stdout/stderr cleanly."""
    proc = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    return proc.returncode, (proc.stdout or "").strip()


def step_extract_tarball(
    tarball_path: Optional[Path],
    install_dir: Path,
    dry_run: bool,
    log: Callable[[str], None],
) -> Tuple[str, str]:
    """Step 1: Extract tarball to ~/Applications/Antigravity (replacing existing)."""
    if tarball_path is None:
        return "FAIL", "No tarball selected for extraction"
    ok, msg = validate_tarball_file(tarball_path)
    if not ok:
        return "FAIL", msg

    if dry_run:
        log(f"[DRY-RUN] Validated tarball: {tarball_path}")
        log(f"[DRY-RUN] Would extract into staging dir and replace {install_dir}")
        return "OK", f"Simulated extraction of {tarball_path.name} -> {install_dir}"

    install_dir.parent.mkdir(parents=True, exist_ok=True)
    staging_dir = Path(tempfile.mkdtemp(prefix=".antigravity-stage-", dir=str(install_dir.parent)))
    backup_dir: Optional[Path] = None

    try:
        tar_bin = shutil.which("tar")
        if tar_bin:
            log(f"Running tar -xzf {tarball_path.name} ...")
            rc, out = _run_cmd([tar_bin, "-xzf", str(tarball_path), "-C", str(staging_dir)])
            if rc != 0:
                return "FAIL", f"tar failed (exit {rc}): {out}"
        else:
            log(f"Extracting with Python tarfile: {tarball_path.name} ...")
            with tarfile.open(tarball_path, "r:gz") as tf:
                if sys.version_info >= (3, 12):
                    tf.extractall(staging_dir, filter="data")
                else:
                    staging_resolved = staging_dir.resolve()
                    for member in tf.getmembers():
                        member_dest = (staging_dir / member.name).resolve()
                        if not str(member_dest).startswith(str(staging_resolved)):
                            raise ValueError(f"Unsafe path in archive: {member.name}")
                    tf.extractall(staging_dir)

        payload_root = _resolve_extracted_root(staging_dir)
        if not (payload_root / "antigravity").exists():
            log("Warning: 'antigravity' binary not found at archive root; proceeding anyway")

        if install_dir.exists() or install_dir.is_symlink():
            backup_dir = install_dir.parent / f".Antigravity.bak.{os.getpid()}"
            if backup_dir.exists():
                shutil.rmtree(backup_dir)
            log(f"Backing up existing install to {backup_dir.name}")
            shutil.move(str(install_dir), str(backup_dir))

        shutil.move(str(payload_root), str(install_dir))
        if backup_dir is not None and backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)

        exe_path = install_dir / "antigravity"
        if exe_path.is_file():
            mode = exe_path.stat().st_mode
            exe_path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

        log(f"Extracted successfully to {install_dir}")
        return "OK", f"Installed to {install_dir}"
    except Exception as exc:
        if backup_dir is not None and backup_dir.exists() and not install_dir.exists():
            try:
                shutil.move(str(backup_dir), str(install_dir))
                log("Restored previous installation after extraction failure")
            except OSError:
                pass
        return "FAIL", f"Extraction error: {exc}"
    finally:
        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)


def step_extract_icon(
    install_dir: Path,
    icon_dest: Path,
    dry_run: bool,
    log: Callable[[str], None],
) -> Tuple[str, str]:
    """Step 2: Extract 512x512 icon from resources/app.asar."""
    asar_path = install_dir / "resources" / "app.asar"
    if dry_run:
        if asar_path.is_file():
            try:
                with asar_path.open("rb") as fh:
                    hdr = fh.read(16)
                    _, _, _, json_len = struct.unpack("<4I", hdr)
                    tree = json.loads(fh.read(json_len).decode("utf-8"))
                    matches = _find_asar_entry(tree, "icon.png")
                    found = matches[0][0] if matches else "none"
                    log(f"[DRY-RUN] Inspected {asar_path} (found: {found})")
            except Exception as exc:
                log(f"[DRY-RUN] Could not inspect existing app.asar: {exc}")
        else:
            log(f"[DRY-RUN] Would inspect {asar_path} after extraction")
        log(f"[DRY-RUN] Would write icon to {icon_dest}")
        return "OK", f"Simulated icon extraction -> {icon_dest}"

    try:
        _, detail = extract_icon_from_asar(asar_path, icon_dest)
        log(detail)
    except Exception as exc:
        return "FAIL", f"Icon extraction failed: {exc}"

    icon_cache_tool = shutil.which("gtk-update-icon-cache")
    hicolor_dir = icon_dest.parent.parent.parent  # ~/.local/share/icons/hicolor
    if icon_cache_tool:
        rc, out = _run_cmd([icon_cache_tool, "-f", "-t", str(hicolor_dir)])
        if rc == 0:
            log("Updated GTK icon cache")
        else:
            log(f"gtk-update-icon-cache returned {rc} (non-fatal): {out}")
            return "WARN", f"Icon saved; gtk-update-icon-cache warned ({rc})"
    else:
        log("gtk-update-icon-cache not found; skipping cache refresh")

    return "OK", f"Icon installed to {icon_dest}"


def build_desktop_entry_content(install_dir: Path, icon_path: Path) -> str:
    """Generate XDG .desktop entry text."""
    exec_bin = install_dir / "antigravity"
    return (
        "[Desktop Entry]\n"
        "Name=Antigravity\n"
        "Comment=Antigravity - Agentic Desktop Application\n"
        "GenericName=AI Development Platform\n"
        f"Exec={exec_bin} %U\n"
        f"Icon={icon_path}\n"
        "Terminal=false\n"
        "Type=Application\n"
        "Categories=Development;IDE;\n"
        "Keywords=AI;Agent;Antigravity;Google;IDE;\n"
        "StartupNotify=true\n"
        "StartupWMClass=antigravity\n"
        "MimeType=x-scheme-handler/antigravity;\n"
    )


def step_install_desktop_entry(
    install_dir: Path,
    icon_path: Path,
    desktop_path: Path,
    dry_run: bool,
    log: Callable[[str], None],
) -> Tuple[str, str]:
    """Step 3: Write antigravity.desktop, validate it, and refresh desktop DB."""
    content = build_desktop_entry_content(install_dir, icon_path)
    if dry_run:
        log(f"[DRY-RUN] Would write {desktop_path}")
        validator = shutil.which("desktop-file-validate")
        if validator:
            with tempfile.NamedTemporaryFile("w", suffix=".desktop", delete=True) as tmp:
                tmp.write(content)
                tmp.flush()
                rc, out = _run_cmd([validator, tmp.name])
                if rc == 0:
                    log("[DRY-RUN] desktop-file-validate passed on generated entry")
                else:
                    log(f"[DRY-RUN] desktop-file-validate warning: {out}")
                    return "WARN", f"Dry-run desktop validation warning: {out}"
        return "OK", f"Simulated desktop entry at {desktop_path}"

    try:
        desktop_path.parent.mkdir(parents=True, exist_ok=True)
        desktop_path.write_text(content, encoding="utf-8")
        log(f"Wrote {desktop_path}")
    except OSError as exc:
        return "FAIL", f"Failed to write desktop entry: {exc}"

    had_warning = False
    validator = shutil.which("desktop-file-validate")
    if validator:
        rc, out = _run_cmd([validator, str(desktop_path)])
        if rc == 0:
            log("desktop-file-validate: OK")
        else:
            had_warning = True
            log(f"desktop-file-validate warning (exit {rc}): {out}")
    else:
        log("desktop-file-validate not installed; skipping validation")

    updater = shutil.which("update-desktop-database")
    if updater:
        rc, out = _run_cmd([updater, str(desktop_path.parent)])
        if rc == 0:
            log("update-desktop-database: OK")
        else:
            had_warning = True
            log(f"update-desktop-database warning (exit {rc}): {out}")
    else:
        log("update-desktop-database not installed; skipping cache update")

    if had_warning:
        return "WARN", f"Installed {desktop_path} with validation/cache warning"
    return "OK", f"Installed and validated {desktop_path}"


def step_register_mime(
    desktop_path: Path,
    dry_run: bool,
    log: Callable[[str], None],
) -> Tuple[str, str]:
    """Step 4: Register antigravity:// URL scheme via xdg-mime."""
    xdg_mime = shutil.which("xdg-mime")
    if not xdg_mime:
        log("xdg-mime not found; cannot register antigravity:// handler")
        return "WARN", "xdg-mime not installed (URL scheme skipped)"

    if dry_run:
        log(f"[DRY-RUN] Would run: xdg-mime default {desktop_path.name} x-scheme-handler/antigravity")
        return "OK", "Simulated xdg-mime URL scheme registration"

    rc, out = _run_cmd([xdg_mime, "default", desktop_path.name, "x-scheme-handler/antigravity"])
    if rc != 0:
        log(f"xdg-mime default failed (exit {rc}): {out}")
        return "WARN", f"xdg-mime returned exit {rc}"

    q_rc, q_out = _run_cmd([xdg_mime, "query", "default", "x-scheme-handler/antigravity"])
    if q_rc == 0 and desktop_path.name in q_out:
        log(f"Registered antigravity:// -> {q_out}")
        return "OK", f"Registered x-scheme-handler/antigravity -> {desktop_path.name}"

    log(f"xdg-mime query returned: {q_out or '(empty)'}")
    return "WARN", "xdg-mime ran, but query did not confirm desktop handler"


def step_create_symlink(
    install_dir: Path,
    bin_link: Path,
    dry_run: bool,
    log: Callable[[str], None],
) -> Tuple[str, str]:
    """Step 5: Create CLI symlink at ~/.local/bin/antigravity."""
    target = install_dir / "antigravity"
    if dry_run:
        log(f"[DRY-RUN] Would symlink {bin_link} -> {target}")
        return "OK", f"Simulated symlink {bin_link} -> {target}"

    try:
        bin_link.parent.mkdir(parents=True, exist_ok=True)
        if bin_link.is_symlink() or bin_link.exists():
            if bin_link.is_dir() and not bin_link.is_symlink():
                return "FAIL", f"Cannot replace directory at {bin_link}"
            bin_link.unlink()
        bin_link.symlink_to(target)
        log(f"Created symlink {bin_link} -> {target}")
    except OSError as exc:
        return "FAIL", f"Failed to create symlink: {exc}"

    if not path_in_env_path(bin_link.parent):
        log(f"Note: {bin_link.parent} is not currently in PATH")
        return "WARN", f"Symlink created ({bin_link.parent} not in PATH)"
    return "OK", f"Symlinked {bin_link} -> {target}"


def step_patch_agy_node(
    install_dir: Path,
    agy_node_path: Path,
    dry_run: bool,
    log: Callable[[str], None],
) -> Tuple[str, str]:
    """Step 6: Patch ~/.config/Antigravity/bin/agy-node if present."""
    if not agy_node_path.exists() and not agy_node_path.is_symlink():
        log(f"{agy_node_path} not present; nothing to patch")
        return "OK", "Not present (skipped cleanly)"

    target_bin = install_dir / "antigravity"

    if dry_run:
        log(f"[DRY-RUN] Found {agy_node_path}; would ensure valid target and +x permissions")
        return "OK", f"Simulated patch of {agy_node_path}"

    try:
        # Case 1: Broken symlink -> repoint to installed antigravity binary
        if agy_node_path.is_symlink():
            if not agy_node_path.exists():
                agy_node_path.unlink()
                agy_node_path.symlink_to(target_bin)
                log(f"Repointed broken symlink {agy_node_path} -> {target_bin}")
                return "OK", f"Repointed broken symlink -> {target_bin}"
            log(f"Symlink {agy_node_path} already resolves cleanly")
            return "OK", "Symlink already valid"

        # Case 2: Regular file -> ensure executable and update stale install path if shell script
        st = agy_node_path.stat()
        new_mode = st.st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
        changed = False
        if new_mode != st.st_mode:
            agy_node_path.chmod(new_mode)
            changed = True
            log(f"Added executable permissions to {agy_node_path}")

        raw = agy_node_path.read_bytes()
        if raw.startswith(b"#!"):
            text = raw.decode("utf-8", errors="replace")
            updated = text
            if "ELECTRON_RUN_AS_NODE" not in updated and str(target_bin) not in updated:
                # Preserve existing script if it invokes node directly, only fix stale Antigravity paths
                for stale in ("/opt/Antigravity/antigravity", "/usr/share/antigravity/antigravity"):
                    if stale in updated:
                        updated = updated.replace(stale, str(target_bin))
            if updated != text:
                backup = agy_node_path.with_suffix(".bak")
                shutil.copy2(agy_node_path, backup)
                agy_node_path.write_text(updated, encoding="utf-8")
                agy_node_path.chmod(new_mode)
                changed = True
                log(f"Patched script path in {agy_node_path} (backup: {backup.name})")

        if changed:
            return "OK", f"Patched {agy_node_path}"
        log(f"{agy_node_path} is already executable and valid")
        return "OK", f"Verified {agy_node_path}"
    except OSError as exc:
        return "WARN", f"Could not patch {agy_node_path}: {exc}"


# ---------------------------------------------------------------------------
# Curses Theme & Drawing Helpers
# ---------------------------------------------------------------------------


class Theme:
    """Manages curses colors with graceful monochrome fallback and box glyphs."""

    def __init__(self) -> None:
        self.has_colors = False
        self.utf8 = supports_utf8()
        self.tl = "┌" if self.utf8 else "+"
        self.tr = "┐" if self.utf8 else "+"
        self.bl = "└" if self.utf8 else "+"
        self.br = "┘" if self.utf8 else "+"
        self.hz = "─" if self.utf8 else "-"
        self.vt = "│" if self.utf8 else "|"
        self.lt = "├" if self.utf8 else "+"
        self.rt = "┤" if self.utf8 else "+"
        self.fill = "█" if self.utf8 else "#"
        self.empty = "░" if self.utf8 else "-"
        self.pointer = "▸" if self.utf8 else ">"
        self.bullet = "•" if self.utf8 else "*"

        try:
            if curses.has_colors():
                curses.start_color()
                try:
                    curses.use_default_colors()
                    bg = -1
                except curses.error:
                    bg = curses.COLOR_BLACK
                curses.init_pair(1, curses.COLOR_CYAN, bg)
                curses.init_pair(2, curses.COLOR_GREEN, bg)
                curses.init_pair(3, curses.COLOR_YELLOW, bg)
                curses.init_pair(4, curses.COLOR_RED, bg)
                curses.init_pair(5, curses.COLOR_BLACK, curses.COLOR_CYAN)
                curses.init_pair(6, curses.COLOR_WHITE, bg)
                self.has_colors = True
        except curses.error:
            self.has_colors = False

    def attr(self, name: str) -> int:
        if not self.has_colors:
            mapping = {
                "accent": curses.A_BOLD,
                "ok": curses.A_BOLD,
                "warn": curses.A_BOLD,
                "fail": curses.A_BOLD | curses.A_REVERSE,
                "select": curses.A_REVERSE,
                "dim": curses.A_DIM,
                "normal": curses.A_NORMAL,
            }
            return mapping.get(name, curses.A_NORMAL)

        mapping = {
            "accent": curses.color_pair(1) | curses.A_BOLD,
            "ok": curses.color_pair(2) | curses.A_BOLD,
            "warn": curses.color_pair(3) | curses.A_BOLD,
            "fail": curses.color_pair(4) | curses.A_BOLD,
            "select": curses.color_pair(5) | curses.A_BOLD,
            "dim": curses.color_pair(6) | curses.A_DIM,
            "normal": curses.color_pair(6),
        }
        return mapping.get(name, curses.A_NORMAL)


def safe_addstr(win: curses.window, y: int, x: int, text: str, attr: int = 0) -> None:
    """Safely draw text clipped to window dimensions, ignoring curses.error."""
    try:
        max_y, max_x = win.getmaxyx()
    except curses.error:
        return
    if y < 0 or y >= max_y or x >= max_x:
        return
    if x < 0:
        text = text[-x:]
        x = 0
    avail = max_x - x
    if avail <= 0 or not text:
        return
    # Avoid writing into bottom-right corner cell which raises curses.error on some terminals
    if y == max_y - 1 and avail > 0:
        avail = max(0, avail - 1)
    if avail <= 0:
        return
    clipped = text[:avail]
    try:
        win.addstr(y, x, clipped, attr)
    except curses.error:
        pass


def draw_box(
    win: curses.window,
    theme: Theme,
    top: int,
    left: int,
    height: int,
    width: int,
    title: str = "",
    attr: Optional[int] = None,
) -> None:
    """Draw a clean box with optional title without raising curses.error."""
    if height < 2 or width < 2:
        return
    border_attr = attr if attr is not None else theme.attr("accent")
    inner_w = width - 2
    safe_addstr(win, top, left, theme.tl + (theme.hz * inner_w) + theme.tr, border_attr)
    if title and inner_w >= 4:
        t_str = f" {title[: inner_w - 2]} "
        safe_addstr(win, top, left + 2, t_str, theme.attr("accent"))
    for row in range(top + 1, top + height - 1):
        safe_addstr(win, row, left, theme.vt, border_attr)
        safe_addstr(win, row, left + width - 1, theme.vt, border_attr)
    safe_addstr(
        win,
        top + height - 1,
        left,
        theme.bl + (theme.hz * inner_w) + theme.br,
        border_attr,
    )


def truncate_text(text: str, max_len: int) -> str:
    """Truncate text neatly with ellipsis."""
    if max_len <= 0:
        return ""
    if len(text) <= max_len:
        return text
    if max_len <= 3:
        return text[:max_len]
    return text[: max_len - 3] + "..."


def prompt_modal_input(
    stdscr: curses.window,
    theme: Theme,
    title: str,
    prompt_label: str,
    initial: str = "",
) -> Optional[str]:
    """Display a centered modal text input dialog. Returns string or None if cancelled."""
    curses.curs_set(1)
    buf = list(initial)
    cursor = len(buf)
    try:
        while True:
            max_y, max_x = stdscr.getmaxyx()
            box_w = min(max(44, max_x - 8), 86)
            box_h = 7
            top = max(0, (max_y - box_h) // 2)
            left = max(0, (max_x - box_w) // 2)

            # Clear modal area
            for r in range(top, min(max_y, top + box_h)):
                safe_addstr(stdscr, r, left, " " * min(box_w, max_x - left), theme.attr("normal"))

            draw_box(stdscr, theme, top, left, box_h, box_w, title=title)
            safe_addstr(stdscr, top + 2, left + 2, truncate_text(prompt_label, box_w - 4), theme.attr("normal"))

            field_w = max(10, box_w - 4)
            text = "".join(buf)
            scroll = max(0, cursor - field_w + 1)
            visible = text[scroll : scroll + field_w]
            safe_addstr(
                stdscr,
                top + 3,
                left + 2,
                visible.ljust(field_w),
                theme.attr("select"),
            )
            safe_addstr(
                stdscr,
                top + 5,
                left + 2,
                truncate_text("Enter: Confirm  |  Esc: Cancel  |  Ctrl-U: Clear", box_w - 4),
                theme.attr("dim"),
            )

            cy = top + 3
            cx = left + 2 + max(0, min(field_w - 1, cursor - scroll))
            try:
                stdscr.move(cy, cx)
            except curses.error:
                pass
            stdscr.refresh()

            key = stdscr.getch()
            if key in (27,):  # Esc
                return None
            if key in (10, 13, curses.KEY_ENTER):
                return "".join(buf).strip()
            if key in (curses.KEY_BACKSPACE, 127, 8):
                if cursor > 0:
                    buf.pop(cursor - 1)
                    cursor -= 1
            elif key == curses.KEY_DC:
                if cursor < len(buf):
                    buf.pop(cursor)
            elif key == curses.KEY_LEFT:
                cursor = max(0, cursor - 1)
            elif key == curses.KEY_RIGHT:
                cursor = min(len(buf), cursor + 1)
            elif key in (1, curses.KEY_HOME):  # Ctrl-A / Home
                cursor = 0
            elif key in (5, curses.KEY_END):  # Ctrl-E / End
                cursor = len(buf)
            elif key == 21:  # Ctrl-U
                buf.clear()
                cursor = 0
            elif 32 <= key <= 126:
                buf.insert(cursor, chr(key))
                cursor += 1
    finally:
        try:
            curses.curs_set(0)
        except curses.error:
            pass


# ---------------------------------------------------------------------------
# TUI Application
# ---------------------------------------------------------------------------


class AntigravityTuiApp:
    """5-screen interactive curses installer."""

    STEPS_TITLES = [
        "1. Preflight",
        "2. Source",
        "3. Options",
        "4. Install",
        "5. Summary",
    ]

    def __init__(
        self,
        stdscr: curses.window,
        cli_tarball: Optional[Path] = None,
        dry_run: bool = False,
    ) -> None:
        self.stdscr = stdscr
        self.theme = Theme()
        self.cli_tarball = cli_tarball
        self.dry_run = dry_run
        self.screen_idx = 0

        # Screen 1 state
        self.preflight_items: List[PreflightItem] = run_preflight_checks()
        self.s1_scroll = 0

        # Screen 2 state
        self.tarballs: List[TarballCandidate] = scan_tarballs(cli_tarball)
        self.s2_cursor = 0
        self.selected_tarball: Optional[Path] = (
            cli_tarball.expanduser().resolve() if cli_tarball is not None else None
        )
        if self.selected_tarball is None and self.tarballs:
            self.selected_tarball = self.tarballs[0].path
        self.s2_message: Tuple[str, str] = ("", "normal")  # (text, theme_attr)
        self.temp_download_dir: Optional[tempfile.TemporaryDirectory] = None

        # Screen 3 state
        self.options: List[InstallOption] = [
            InstallOption(
                key="extract",
                label="Extract to ~/Applications/Antigravity (replace existing)",
                description="Extracts archive safely and replaces any previous install",
                enabled=True,
            ),
            InstallOption(
                key="icon",
                label="Extract 512x512 icon from resources/app.asar",
                description="Recursively locates icon.png inside app.asar & updates cache",
                enabled=True,
            ),
            InstallOption(
                key="desktop",
                label="Install XDG desktop entry & validate",
                description=f"Writes {DEFAULT_DESKTOP_PATH} & runs validator",
                enabled=True,
            ),
            InstallOption(
                key="mime",
                label="Register antigravity:// URL scheme (xdg-mime)",
                description="Associates x-scheme-handler/antigravity with desktop entry",
                enabled=True,
            ),
            InstallOption(
                key="symlink",
                label="Create CLI symlink (~/.local/bin/antigravity)",
                description="Links ~/.local/bin/antigravity -> ~/Applications/Antigravity/antigravity",
                enabled=True,
            ),
            InstallOption(
                key="agy_node",
                label="Patch ~/.config/Antigravity/bin/agy-node if present",
                description="Fixes broken symlink or script permissions if agy-node exists",
                enabled=True,
            ),
        ]
        self.s3_cursor = 0

        # Screen 4 & 5 state
        self.step_states: List[StepProgress] = []
        self.logs: List[str] = []
        self.install_started = False
        self.install_finished = False
        self.s5_scroll = 0

    def cleanup(self) -> None:
        if self.temp_download_dir is not None:
            try:
                self.temp_download_dir.cleanup()
            except OSError:
                pass
            self.temp_download_dir = None

    def _render_chrome(self, footer_hint: str) -> Tuple[int, int, int, int]:
        """Draw outer frame, header, step breadcrumb, and footer.

        Returns usable content bounds: (top, left, height, width).
        """
        self.stdscr.erase()
        max_y, max_x = self.stdscr.getmaxyx()

        if max_y < 14 or max_x < 50:
            msg1 = "Terminal too small"
            msg2 = f"Current: {max_x}x{max_y}  (Minimum: 50x14)"
            msg3 = "Resize window or press 'q' to quit"
            safe_addstr(self.stdscr, max(0, max_y // 2 - 1), max(0, (max_x - len(msg1)) // 2), msg1, self.theme.attr("warn"))
            safe_addstr(self.stdscr, max(0, max_y // 2), max(0, (max_x - len(msg2)) // 2), msg2, self.theme.attr("normal"))
            safe_addstr(self.stdscr, max(0, max_y // 2 + 1), max(0, (max_x - len(msg3)) // 2), msg3, self.theme.attr("dim"))
            self.stdscr.refresh()
            return (0, 0, 0, 0)

        draw_box(self.stdscr, self.theme, 0, 0, max_y, max_x, title=APP_VERSION_TITLE)

        # Dry run badge + step breadcrumb bar
        badge = "[DRY-RUN]" if self.dry_run else "[LIVE]"
        badge_attr = self.theme.attr("warn") if self.dry_run else self.theme.attr("ok")
        safe_addstr(self.stdscr, 1, max_x - len(badge) - 2, badge, badge_attr)

        col = 2
        for idx, title in enumerate(self.STEPS_TITLES):
            if idx == self.screen_idx:
                attr = self.theme.attr("select")
                txt = f" {title} "
            elif idx < self.screen_idx:
                attr = self.theme.attr("ok")
                txt = f" {title} "
            else:
                attr = self.theme.attr("dim")
                txt = f" {title} "
            if col + len(txt) < max_x - len(badge) - 3:
                safe_addstr(self.stdscr, 1, col, txt, attr)
                col += len(txt) + 1

        # Divider below breadcrumb
        safe_addstr(
            self.stdscr,
            2,
            0,
            self.theme.lt + (self.theme.hz * (max_x - 2)) + self.theme.rt,
            self.theme.attr("accent"),
        )

        # Divider above footer
        safe_addstr(
            self.stdscr,
            max_y - 3,
            0,
            self.theme.lt + (self.theme.hz * (max_x - 2)) + self.theme.rt,
            self.theme.attr("accent"),
        )
        safe_addstr(
            self.stdscr,
            max_y - 2,
            2,
            truncate_text(footer_hint, max_x - 4),
            self.theme.attr("dim"),
        )
        return (3, 2, max_y - 6, max_x - 4)

    # ------------------------------------------------------------------
    # Screen 1: Welcome & System Preflight
    # ------------------------------------------------------------------

    def _draw_screen1(self) -> None:
        top, left, height, width = self._render_chrome(
            "Up/Down or j/k: Scroll  |  r: Recheck  |  Enter: Continue  |  q: Quit"
        )
        if height <= 0:
            return

        safe_addstr(
            self.stdscr,
            top,
            left,
            truncate_text("Welcome! Reviewing system prerequisites and Antigravity environment:", width),
            self.theme.attr("normal"),
        )

        list_top = top + 2
        list_h = max(1, height - 4)
        total = len(self.preflight_items)
        max_scroll = max(0, total - list_h)
        self.s1_scroll = max(0, min(self.s1_scroll, max_scroll))

        for row_i in range(list_h):
            idx = self.s1_scroll + row_i
            if idx >= total:
                break
            item = self.preflight_items[idx]
            y = list_top + row_i
            tag = f"[{item.status:4s}]"
            tag_attr = {
                "OK": self.theme.attr("ok"),
                "WARN": self.theme.attr("warn"),
                "MISS": self.theme.attr("fail"),
                "INFO": self.theme.attr("accent"),
            }.get(item.status, self.theme.attr("normal"))

            safe_addstr(self.stdscr, y, left, tag, tag_attr)
            label_w = min(30, max(16, width // 3))
            safe_addstr(
                self.stdscr,
                y,
                left + len(tag) + 1,
                truncate_text(item.label, label_w).ljust(label_w),
                self.theme.attr("normal"),
            )
            detail_x = left + len(tag) + 1 + label_w + 1
            safe_addstr(
                self.stdscr,
                y,
                detail_x,
                truncate_text(item.detail, max(0, left + width - detail_x)),
                self.theme.attr("dim"),
            )

        counts = {"OK": 0, "WARN": 0, "MISS": 0, "INFO": 0}
        for it in self.preflight_items:
            counts[it.status] = counts.get(it.status, 0) + 1
        summary = (
            f"Summary: {counts['OK']} OK, {counts['WARN']} Warn, "
            f"{counts['INFO']} Info, {counts['MISS']} Missing"
        )
        if total > list_h:
            summary += f"   (Showing {self.s1_scroll + 1}-{min(total, self.s1_scroll + list_h)}/{total})"
        safe_addstr(self.stdscr, top + height - 1, left, truncate_text(summary, width), self.theme.attr("accent"))
        self.stdscr.refresh()

    def _handle_screen1(self, key: int) -> bool:
        if key in (curses.KEY_UP, ord("k")):
            self.s1_scroll = max(0, self.s1_scroll - 1)
        elif key in (curses.KEY_DOWN, ord("j")):
            self.s1_scroll += 1
        elif key == ord("r"):
            self.preflight_items = run_preflight_checks()
            self.s1_scroll = 0
        elif key in (10, 13, curses.KEY_ENTER):
            self.screen_idx = 1
        elif key in (ord("q"), ord("Q")):
            return False
        return True

    # ------------------------------------------------------------------
    # Screen 2: Source Selection
    # ------------------------------------------------------------------

    def _s2_menu_items(self) -> List[Tuple[str, str]]:
        """Return list of (kind, display_label) for Screen 2."""
        rows: List[Tuple[str, str]] = []
        for cand in self.tarballs:
            is_selected = self.selected_tarball is not None and cand.path == self.selected_tarball
            mark = f"({self.theme.bullet})" if is_selected else "( )"
            rows.append(("tarball", f"{mark} {cand.label}"))
        rows.append(("custom", "[+] Enter custom local tarball path..."))
        rows.append(("url", "[+] Enter download URL (.tar.gz)..."))
        rows.append(("rescan", "[~] Rescan ~/Downloads and current directory"))
        return rows

    def _draw_screen2(self) -> None:
        top, left, height, width = self._render_chrome(
            "Up/Down or j/k: Move  |  Space/Enter: Select/Proceed  |  b: Back  |  q: Quit"
        )
        if height <= 0:
            return

        safe_addstr(
            self.stdscr,
            top,
            left,
            truncate_text("Select an Antigravity .tar.gz source archive:", width),
            self.theme.attr("normal"),
        )

        selected_str = str(self.selected_tarball) if self.selected_tarball else "(none selected)"
        safe_addstr(
            self.stdscr,
            top + 1,
            left,
            truncate_text(f"Active source: {selected_str}", width),
            self.theme.attr("ok") if self.selected_tarball else self.theme.attr("warn"),
        )

        rows = self._s2_menu_items()
        self.s2_cursor = max(0, min(self.s2_cursor, len(rows) - 1))
        list_top = top + 3
        list_h = max(1, height - 5)
        start = max(0, self.s2_cursor - list_h + 1)

        if not self.tarballs:
            safe_addstr(
                self.stdscr,
                list_top,
                left,
                truncate_text("No Antigravity*.tar.gz found in ~/Downloads or current dir.", width),
                self.theme.attr("dim"),
            )
            offset_y = 1
        else:
            offset_y = 0

        for i in range(list_h - offset_y):
            idx = start + i
            if idx >= len(rows):
                break
            _, text = rows[idx]
            y = list_top + offset_y + i
            is_cur = idx == self.s2_cursor
            prefix = f"{self.theme.pointer} " if is_cur else "  "
            attr = self.theme.attr("select") if is_cur else self.theme.attr("normal")
            line = truncate_text(prefix + text, width)
            if is_cur:
                line = line.ljust(width)
            safe_addstr(self.stdscr, y, left, line, attr)

        msg_text, msg_attr_name = self.s2_message
        if msg_text:
            safe_addstr(
                self.stdscr,
                top + height - 1,
                left,
                truncate_text(msg_text, width),
                self.theme.attr(msg_attr_name),
            )
        self.stdscr.refresh()

    def _download_with_progress(self, url: str) -> None:
        if self.temp_download_dir is None:
            self.temp_download_dir = tempfile.TemporaryDirectory(prefix="antigravity-dl-")
        dest_dir = Path(self.temp_download_dir.name)

        max_y, max_x = self.stdscr.getmaxyx()
        box_w = min(max(44, max_x - 8), 76)
        box_h = 6
        top = max(0, (max_y - box_h) // 2)
        left = max(0, (max_x - box_w) // 2)

        last_draw = [0.0]

        def on_progress(downloaded: int, total: Optional[int]) -> None:
            now = time.monotonic()
            if now - last_draw[0] < 0.08 and (total is None or downloaded < total):
                return
            last_draw[0] = now
            for r in range(top, min(max_y, top + box_h)):
                safe_addstr(self.stdscr, r, left, " " * min(box_w, max_x - left), self.theme.attr("normal"))
            draw_box(self.stdscr, self.theme, top, left, box_h, box_w, title="Downloading Tarball")
            safe_addstr(self.stdscr, top + 2, left + 2, truncate_text(url, box_w - 4), self.theme.attr("dim"))
            bar_w = max(10, box_w - 22)
            if total and total > 0:
                frac = min(1.0, downloaded / total)
                filled = int(bar_w * frac)
                bar = (self.theme.fill * filled) + (self.theme.empty * (bar_w - filled))
                status = f"[{bar}] {int(frac * 100):3d}% ({format_bytes(downloaded)})"
            else:
                status = f"Downloaded {format_bytes(downloaded)}..."
            safe_addstr(self.stdscr, top + 3, left + 2, truncate_text(status, box_w - 4), self.theme.attr("ok"))
            self.stdscr.refresh()

        on_progress(0, None)
        downloaded_path = download_tarball(url, dest_dir, progress_cb=on_progress)
        ok, msg = validate_tarball_file(downloaded_path)
        if not ok:
            self.s2_message = (msg, "fail")
            return
        self.selected_tarball = downloaded_path
        self.tarballs = [
            TarballCandidate(
                label=f"{downloaded_path.name} ({format_bytes(downloaded_path.stat().st_size)}) [url]",
                path=downloaded_path,
                url=url,
                size_bytes=downloaded_path.stat().st_size,
                source_tag="url",
            )
        ] + [t for t in self.tarballs if t.path != downloaded_path]
        self.s2_cursor = 0
        self.s2_message = (f"Downloaded to {downloaded_path}", "ok")

    def _handle_screen2(self, key: int) -> bool:
        rows = self._s2_menu_items()
        if key in (curses.KEY_UP, ord("k")):
            self.s2_cursor = max(0, self.s2_cursor - 1)
        elif key in (curses.KEY_DOWN, ord("j")):
            self.s2_cursor = min(len(rows) - 1, self.s2_cursor + 1)
        elif key in (ord("b"), ord("B")):
            self.screen_idx = 0
        elif key in (ord("q"), ord("Q")):
            return False
        elif key in (ord(" "), 10, 13, curses.KEY_ENTER):
            kind, _ = rows[self.s2_cursor]
            if kind == "tarball":
                cand = self.tarballs[self.s2_cursor]
                if cand.path is not None:
                    self.selected_tarball = cand.path
                    ok, msg = validate_tarball_file(cand.path)
                    if key == ord(" "):
                        self.s2_message = (msg, "ok" if ok else "fail")
                    else:
                        if ok:
                            self.s2_message = ("", "normal")
                            self.screen_idx = 2
                        else:
                            self.s2_message = (msg, "fail")
            elif kind == "custom":
                entered = prompt_modal_input(
                    self.stdscr,
                    self.theme,
                    "Custom Tarball Path",
                    "Enter path to Antigravity .tar.gz:",
                    str(self.selected_tarball or ""),
                )
                if entered:
                    custom_path = Path(entered).expanduser()
                    ok, msg = validate_tarball_file(custom_path)
                    if ok:
                        resolved = custom_path.resolve()
                        self.selected_tarball = resolved
                        if all(t.path != resolved for t in self.tarballs):
                            st_size = resolved.stat().st_size
                            self.tarballs.insert(
                                0,
                                TarballCandidate(
                                    label=f"{resolved.name} ({format_bytes(st_size)}) [custom]",
                                    path=resolved,
                                    size_bytes=st_size,
                                    source_tag="custom",
                                ),
                            )
                            self.s2_cursor = 0
                        self.s2_message = (msg, "ok")
                    else:
                        self.s2_message = (msg, "fail")
            elif kind == "url":
                url = prompt_modal_input(
                    self.stdscr,
                    self.theme,
                    "Download Tarball URL",
                    "Enter https:// URL to Antigravity .tar.gz:",
                )
                if url:
                    try:
                        self._download_with_progress(url)
                    except Exception as exc:
                        self.s2_message = (f"Download failed: {exc}", "fail")
            elif kind == "rescan":
                self.tarballs = scan_tarballs(self.cli_tarball)
                self.s2_cursor = 0
                self.s2_message = (f"Found {len(self.tarballs)} tarball(s)", "accent")
        return True

    # ------------------------------------------------------------------
    # Screen 3: Install Options
    # ------------------------------------------------------------------

    def _draw_screen3(self) -> None:
        top, left, height, width = self._render_chrome(
            "Up/Down or j/k: Move  |  Space: Toggle  |  a: All/None  |  Enter: Install  |  b: Back  |  q: Quit"
        )
        if height <= 0:
            return

        src_text = f"Source: {self.selected_tarball}" if self.selected_tarball else "Source: (none — extract disabled or dry-run)"
        safe_addstr(self.stdscr, top, left, truncate_text(src_text, width), self.theme.attr("accent"))

        list_top = top + 2
        for idx, opt in enumerate(self.options):
            y = list_top + idx * 2
            if y >= top + height - 2:
                break
            is_cur = idx == self.s3_cursor
            box = "[x]" if opt.enabled else "[ ]"
            prefix = f"{self.theme.pointer} " if is_cur else "  "
            line = truncate_text(f"{prefix}{box} {opt.label}", width)
            if is_cur:
                line = line.ljust(width)
                attr = self.theme.attr("select")
            else:
                attr = self.theme.attr("ok") if opt.enabled else self.theme.attr("dim")
            safe_addstr(self.stdscr, y, left, line, attr)
            if y + 1 < top + height - 1:
                safe_addstr(
                    self.stdscr,
                    y + 1,
                    left + 6,
                    truncate_text(opt.description, max(0, width - 6)),
                    self.theme.attr("dim"),
                )

        enabled_count = sum(1 for o in self.options if o.enabled)
        hint = f"{enabled_count}/{len(self.options)} steps enabled."
        if self.dry_run:
            hint += " DRY-RUN active: ~/Applications, ~/.local, ~/.config will NOT be modified."
        safe_addstr(self.stdscr, top + height - 1, left, truncate_text(hint, width), self.theme.attr("warn" if self.dry_run else "normal"))
        self.stdscr.refresh()

    def _handle_screen3(self, key: int) -> bool:
        if key in (curses.KEY_UP, ord("k")):
            self.s3_cursor = max(0, self.s3_cursor - 1)
        elif key in (curses.KEY_DOWN, ord("j")):
            self.s3_cursor = min(len(self.options) - 1, self.s3_cursor + 1)
        elif key == ord(" "):
            opt = self.options[self.s3_cursor]
            opt.enabled = not opt.enabled
        elif key in (ord("a"), ord("A")):
            all_on = all(o.enabled for o in self.options)
            for opt in self.options:
                opt.enabled = not all_on
        elif key in (ord("b"), ord("B")):
            self.screen_idx = 1
        elif key in (ord("q"), ord("Q")):
            return False
        elif key in (10, 13, curses.KEY_ENTER):
            self.install_started = False
            self.install_finished = False
            self.screen_idx = 3
        return True

    # ------------------------------------------------------------------
    # Screen 4: Installing (Live Progress & Logs)
    # ------------------------------------------------------------------

    def _draw_screen4(self) -> None:
        footer = (
            "Enter: View Summary  |  q: Quit"
            if self.install_finished
            else "Installing... please wait"
        )
        top, left, height, width = self._render_chrome(footer)
        if height <= 0:
            return

        enabled_steps = [s for s in self.step_states if s.enabled]
        total_enabled = max(1, len(enabled_steps))
        done_count = sum(1 for s in enabled_steps if s.status in ("OK", "WARN", "FAIL"))
        frac = done_count / total_enabled

        bar_w = max(10, min(42, width - 26))
        filled = int(bar_w * frac)
        bar = (self.theme.fill * filled) + (self.theme.empty * (bar_w - filled))
        prog_line = f"Progress: [{bar}] {int(frac * 100):3d}% ({done_count}/{total_enabled})"
        safe_addstr(self.stdscr, top, left, truncate_text(prog_line, width), self.theme.attr("accent"))

        # Step status rows
        step_y = top + 2
        for st in self.step_states:
            if step_y >= top + height - 4:
                break
            badge = f"[{st.status:4s}]"
            attr = {
                "WAIT": self.theme.attr("dim"),
                "SKIP": self.theme.attr("dim"),
                "RUN": self.theme.attr("warn"),
                "OK": self.theme.attr("ok"),
                "WARN": self.theme.attr("warn"),
                "FAIL": self.theme.attr("fail"),
            }.get(st.status, self.theme.attr("normal"))
            safe_addstr(self.stdscr, step_y, left, badge, attr)
            label_w = min(46, max(20, width // 2))
            safe_addstr(
                self.stdscr,
                step_y,
                left + len(badge) + 1,
                truncate_text(st.label, label_w).ljust(label_w),
                self.theme.attr("normal") if st.enabled else self.theme.attr("dim"),
            )
            msg_x = left + len(badge) + 1 + label_w + 1
            safe_addstr(
                self.stdscr,
                step_y,
                msg_x,
                truncate_text(st.message, max(0, left + width - msg_x)),
                self.theme.attr("dim"),
            )
            step_y += 1

        # Live logs box
        log_top = step_y + 1
        log_h = (top + height) - log_top
        if log_h >= 4:
            draw_box(self.stdscr, self.theme, log_top, left, log_h, width, title="Install Logs")
            inner_h = log_h - 2
            recent = self.logs[-inner_h:] if inner_h > 0 else []
            for idx, entry in enumerate(recent):
                safe_addstr(
                    self.stdscr,
                    log_top + 1 + idx,
                    left + 2,
                    truncate_text(entry, max(0, width - 4)),
                    self.theme.attr("dim"),
                )
        self.stdscr.refresh()

    def _append_log(self, message: str) -> None:
        stamp = datetime.datetime.now().strftime("%H:%M:%S")
        self.logs.append(f"[{stamp}] {message}")
        self._draw_screen4()

    def _run_installation(self) -> None:
        self.install_started = True
        self.logs = []
        self.step_states = [
            StepProgress(
                key=opt.key,
                label=opt.label,
                enabled=opt.enabled,
                status="WAIT" if opt.enabled else "SKIP",
                message="Disabled by user" if not opt.enabled else "Queued",
            )
            for opt in self.options
        ]
        self._append_log(
            "Starting DRY-RUN simulation..." if self.dry_run else "Starting Antigravity installation..."
        )

        executors: Dict[str, Callable[[], Tuple[str, str]]] = {
            "extract": lambda: step_extract_tarball(
                self.selected_tarball, DEFAULT_INSTALL_DIR, self.dry_run, self._append_log
            ),
            "icon": lambda: step_extract_icon(
                DEFAULT_INSTALL_DIR, DEFAULT_ICON_PATH, self.dry_run, self._append_log
            ),
            "desktop": lambda: step_install_desktop_entry(
                DEFAULT_INSTALL_DIR,
                DEFAULT_ICON_PATH,
                DEFAULT_DESKTOP_PATH,
                self.dry_run,
                self._append_log,
            ),
            "mime": lambda: step_register_mime(
                DEFAULT_DESKTOP_PATH, self.dry_run, self._append_log
            ),
            "symlink": lambda: step_create_symlink(
                DEFAULT_INSTALL_DIR, DEFAULT_BIN_LINK, self.dry_run, self._append_log
            ),
            "agy_node": lambda: step_patch_agy_node(
                DEFAULT_INSTALL_DIR, DEFAULT_AGY_NODE_PATH, self.dry_run, self._append_log
            ),
        }

        for st in self.step_states:
            if not st.enabled:
                continue
            st.status = "RUN"
            st.message = "Running..."
            self._draw_screen4()
            try:
                status, detail = executors[st.key]()
            except Exception as exc:
                status, detail = "FAIL", f"Unhandled error: {exc}"
                self._append_log(detail)
            st.status = status
            st.message = detail
            self._draw_screen4()

        self.install_finished = True
        self._append_log("All selected steps finished. Press Enter to view summary.")
        self._draw_screen4()

    def _handle_screen4(self, key: int) -> bool:
        if not self.install_finished:
            return True
        if key in (10, 13, curses.KEY_ENTER):
            self.s5_scroll = 0
            self.screen_idx = 4
        elif key in (ord("q"), ord("Q")):
            return False
        return True

    # ------------------------------------------------------------------
    # Screen 5: Summary
    # ------------------------------------------------------------------

    def _summary_lines(self) -> List[Tuple[str, str]]:
        lines: List[Tuple[str, str]] = []
        fails = [s for s in self.step_states if s.status == "FAIL"]
        warns = [s for s in self.step_states if s.status == "WARN"]

        if self.dry_run:
            headline = "Dry-Run Simulation Complete (no system files modified)"
            h_attr = "warn"
        elif fails:
            headline = f"Installation Finished with {len(fails)} Failure(s)"
            h_attr = "fail"
        elif warns:
            headline = f"Installation Complete with {len(warns)} Warning(s)"
            h_attr = "warn"
        else:
            headline = "Antigravity Installation Complete!"
            h_attr = "ok"

        lines.append((headline, h_attr))
        lines.append(("", "normal"))
        lines.append(("Installed / Target Paths:", "accent"))
        lines.append((f"  App Dir      : {DEFAULT_INSTALL_DIR}", "normal"))
        lines.append((f"  Icon (512px) : {DEFAULT_ICON_PATH}", "normal"))
        lines.append((f"  Desktop File : {DEFAULT_DESKTOP_PATH}", "normal"))
        lines.append((f"  CLI Symlink  : {DEFAULT_BIN_LINK}", "normal"))
        lines.append((f"  URL Scheme   : antigravity:// -> {DEFAULT_DESKTOP_PATH.name}", "normal"))
        lines.append(("", "normal"))

        lines.append(("Step Results:", "accent"))
        for st in self.step_states:
            attr = {
                "OK": "ok",
                "WARN": "warn",
                "FAIL": "fail",
            }.get(st.status, "dim")
            lines.append((f"  [{st.status:4s}] {st.label} -- {st.message}", attr))

        # Collect warnings
        warnings_list: List[str] = []
        if not path_in_env_path(DEFAULT_BIN_LINK.parent):
            warnings_list.append(
                f"{DEFAULT_BIN_LINK.parent} is not in PATH. Add: export PATH=\"$HOME/.local/bin:$PATH\""
            )
        if (
            os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland"
            and not os.environ.get("ELECTRON_OZONE_PLATFORM_HINT")
        ):
            warnings_list.append(
                "Wayland detected without ELECTRON_OZONE_PLATFORM_HINT (consider setting 'auto')."
            )
        for st in warns:
            warnings_list.append(f"{st.label}: {st.message}")
        for st in fails:
            warnings_list.append(f"FAILED - {st.label}: {st.message}")

        if warnings_list:
            lines.append(("", "normal"))
            lines.append(("Warnings & Notes:", "warn"))
            for w in warnings_list:
                lines.append((f"  * {w}", "warn"))

        lines.append(("", "normal"))
        lines.append(("How to Launch:", "accent"))
        if path_in_env_path(DEFAULT_BIN_LINK.parent):
            lines.append(("  CLI          : antigravity", "ok"))
        else:
            lines.append((f"  CLI          : {DEFAULT_BIN_LINK}", "ok"))
        lines.append(("  Desktop      : Open 'Antigravity' from your application launcher", "ok"))
        return lines

    def _draw_screen5(self) -> None:
        top, left, height, width = self._render_chrome(
            "Up/Down or j/k: Scroll  |  b: Back to Options  |  Enter/q: Finish & Exit"
        )
        if height <= 0:
            return

        lines = self._summary_lines()
        max_scroll = max(0, len(lines) - height)
        self.s5_scroll = max(0, min(self.s5_scroll, max_scroll))

        for row_i in range(height):
            idx = self.s5_scroll + row_i
            if idx >= len(lines):
                break
            text, attr_name = lines[idx]
            safe_addstr(
                self.stdscr,
                top + row_i,
                left,
                truncate_text(text, width),
                self.theme.attr(attr_name),
            )
        self.stdscr.refresh()

    def _handle_screen5(self, key: int) -> bool:
        if key in (curses.KEY_UP, ord("k")):
            self.s5_scroll = max(0, self.s5_scroll - 1)
        elif key in (curses.KEY_DOWN, ord("j")):
            self.s5_scroll += 1
        elif key in (ord("b"), ord("B")):
            self.screen_idx = 2
        elif key in (10, 13, curses.KEY_ENTER, ord("q"), ord("Q")):
            return False
        return True

    # ------------------------------------------------------------------
    # Main Loop
    # ------------------------------------------------------------------

    def run(self) -> int:
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        self.stdscr.keypad(True)

        running = True
        while running:
            if self.screen_idx == 0:
                self._draw_screen1()
            elif self.screen_idx == 1:
                self._draw_screen2()
            elif self.screen_idx == 2:
                self._draw_screen3()
            elif self.screen_idx == 3:
                self._draw_screen4()
                if not self.install_started:
                    self._run_installation()
            elif self.screen_idx == 4:
                self._draw_screen5()

            key = self.stdscr.getch()
            if key == curses.KEY_RESIZE:
                try:
                    curses.update_lines_cols()
                except AttributeError:
                    pass
                continue

            if self.screen_idx == 0:
                running = self._handle_screen1(key)
            elif self.screen_idx == 1:
                running = self._handle_screen2(key)
            elif self.screen_idx == 2:
                running = self._handle_screen3(key)
            elif self.screen_idx == 3:
                running = self._handle_screen4(key)
            elif self.screen_idx == 4:
                running = self._handle_screen5(key)

        return 0


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="antigravity_tui.py",
        description="Interactive curses TUI installer for Antigravity on Linux.",
    )
    parser.add_argument(
        "--tarball",
        type=Path,
        default=None,
        metavar="PATH",
        help="Pre-select an Antigravity .tar.gz tarball path",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simulate install steps without modifying ~/Applications, ~/.local, or ~/.config",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Run preflight checks non-interactively, print JSON summary, and exit",
    )
    parser.add_argument(
        "--text",
        action="store_true",
        help="With --check, print human-readable text summary instead of JSON",
    )
    return parser.parse_args(argv)


def print_check_summary(as_text: bool = False) -> int:
    """Run non-interactive preflight check and print JSON or text summary."""
    items = run_preflight_checks()
    report = build_preflight_report(items)
    if as_text:
        print(f"=== {APP_NAME} Preflight Check ===")
        for item in items:
            print(f"[{item.status:4s}] {item.label:<38} {item.detail}")
        print(f"Ready: {report['ready']} | Summary: {report['summary']}")
        tarballs = report["discovered_tarballs"]
        if tarballs:
            print("Discovered tarballs:")
            for tb in tarballs:
                print(f"  - {tb['path']} ({format_bytes(tb['size_bytes'])})")
        else:
            print("Discovered tarballs: none in ~/Downloads or current dir")
    else:
        print(json.dumps(report, indent=2))
    return 0 if report["ready"] else 1


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)

    if args.check:
        return print_check_summary(as_text=args.text)

    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass
    os.environ.setdefault("ESCDELAY", "25")

    def _wrapped(stdscr: curses.window) -> int:
        app = AntigravityTuiApp(
            stdscr,
            cli_tarball=args.tarball,
            dry_run=args.dry_run,
        )
        try:
            return app.run()
        finally:
            app.cleanup()

    try:
        return curses.wrapper(_wrapped)
    except KeyboardInterrupt:
        return 130
    except curses.error as exc:
        print(
            f"Terminal curses initialization failed ({exc}). Try running with --check or in a standard terminal.",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
