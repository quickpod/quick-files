#!/usr/bin/env python3
"""Sidebar places: XDG user directories, trash, and mounted volumes."""

from __future__ import annotations

import os
from typing import NamedTuple


class Place(NamedTuple):
    label: str
    path: str
    icon: str          # freedesktop icon name (neutral, from the system theme)
    kind: str          # "place" | "device" | "trash"


def _xdg_user_dirs() -> dict[str, str]:
    """Parse ~/.config/user-dirs.dirs (no external deps)."""
    conf = os.path.join(
        os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
        "user-dirs.dirs")
    out: dict[str, str] = {}
    try:
        with open(conf, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                val = val.strip().strip('"').replace("$HOME", os.path.expanduser("~"))
                out[key.strip()] = val
    except OSError:
        pass
    return out


def standard_places() -> list[Place]:
    home = os.path.expanduser("~")
    xdg = _xdg_user_dirs()

    def dirof(key: str, fallback: str) -> str:
        p = xdg.get(key, os.path.join(home, fallback))
        return p

    cands = [
        Place("Home",      home,                                  "user-home",        "place"),
        Place("Desktop",   dirof("XDG_DESKTOP_DIR", "Desktop"),   "user-desktop",     "place"),
        Place("Documents", dirof("XDG_DOCUMENTS_DIR", "Documents"), "folder-documents", "place"),
        Place("Downloads", dirof("XDG_DOWNLOAD_DIR", "Downloads"), "folder-download",  "place"),
        Place("Pictures",  dirof("XDG_PICTURES_DIR", "Pictures"), "folder-pictures",  "place"),
        Place("Music",     dirof("XDG_MUSIC_DIR", "Music"),       "folder-music",     "place"),
        Place("Videos",    dirof("XDG_VIDEOS_DIR", "Videos"),     "folder-videos",    "place"),
    ]
    # Home always shows; the others only when they exist (a fresh server user
    # should not see six dead entries)
    return [p for p in cands if p.label == "Home" or os.path.isdir(p.path)]


def trash_place() -> Place:
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return Place("Trash", os.path.join(base, "Trash", "files"), "user-trash", "trash")


_SKIP_FS = {"proc", "sysfs", "devtmpfs", "devpts", "tmpfs", "cgroup", "cgroup2",
            "securityfs", "pstore", "efivarfs", "bpf", "autofs", "mqueue",
            "hugetlbfs", "debugfs", "tracefs", "fusectl", "configfs", "ramfs",
            "binfmt_misc", "rpc_pipefs", "nsfs", "overlay", "squashfs",
            "fuse.gvfsd-fuse", "fuse.portal"}


def base_disk(devname: str) -> str:
    """Partition device -> its disk: 'sda3'->'sda', 'nvme0n1p2'->'nvme0n1',
    'mmcblk0p1'->'mmcblk0'."""
    import re
    m = re.match(r"^(nvme\d+n\d+|mmcblk\d+|loop\d+)(p\d+)?$", devname)
    if m:
        return m.group(1)
    return devname.rstrip("0123456789")


def is_removable(dev: str) -> bool:
    """Is /dev/<x> on a removable (USB / card) disk?  Reads sysfs; also
    treats a USB bus link as removable (many USB disks report removable=0)."""
    name = os.path.basename(dev)
    disk = base_disk(name)
    try:
        with open(f"/sys/block/{disk}/removable", encoding="ascii") as f:
            if f.read().strip() == "1":
                return True
    except OSError:
        pass
    try:
        return "/usb" in os.path.realpath(f"/sys/block/{disk}")
    except OSError:
        return False


def mounted_volumes() -> list[Place]:
    """Real storage mounts.  kind 'device' = internal partitions, kind
    'usb' = removable media -- the sidebar shows them in separate sections
    so a USB stick can never be mistaken for a fixed partition."""
    out: list[Place] = []
    seen: set[str] = set()
    try:
        with open("/proc/mounts", encoding="utf-8") as f:
            lines = f.readlines()
    except OSError:
        return out
    for line in lines:
        parts = line.split()
        if len(parts) < 3:
            continue
        dev, mnt, fstype = parts[0], parts[1], parts[2]
        mnt = mnt.replace("\\040", " ")
        if fstype in _SKIP_FS or not dev.startswith("/dev/"):
            continue
        if mnt in ("/boot", "/boot/efi") or mnt.startswith("/snap"):
            continue
        if mnt in seen:
            continue
        seen.add(mnt)
        removable = is_removable(dev)
        devname = os.path.basename(dev)
        if mnt == "/":
            label, icon, kind = "System", "drive-harddisk-root", "device"
        elif removable:
            label = os.path.basename(mnt) or devname
            icon, kind = "drive-removable-media-usb", "usb"
        else:
            base = os.path.basename(mnt) or devname
            label = f"{base} ({devname})" if base != devname else base
            icon, kind = "drive-harddisk", "device"
        out.append(Place(label, mnt, icon, kind))
    out.sort(key=lambda p: (p.path != "/", p.label.lower()))
    return out
