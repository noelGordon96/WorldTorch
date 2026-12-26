"""OneDrive sync-status check (spike, not part of the app).

Answers an open design question: can Python read, per file, whether
OneDrive reports that file as synced? It asks the Windows Cloud Files API
(cldapi.dll), the same per-file state Explorer uses for its cloud and
checkmark icons. Standard library only (ctypes).

Usage:
  python onedrive_sync_check.py check PATH [PATH ...]
      Print the sync state of each file or folder once.
  python onedrive_sync_check.py watch PATH [--interval SECONDS]
      Print the state whenever it changes. Useful while pausing OneDrive,
      going offline, or editing the file.
  python onedrive_sync_check.py selftest FOLDER
      Write a temporary file in FOLDER (which must be inside OneDrive),
      confirm it reads NOT SYNCED right away and SYNCED once uploaded,
      then do the same after an edit, then delete it.
"""

import argparse
import ctypes
import os
import sys
import time
import uuid
from ctypes import wintypes

if sys.platform != "win32":
    sys.exit("Windows only.")

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
cldapi = ctypes.WinDLL("cldapi")
ntdll = ctypes.WinDLL("ntdll")

# By default Windows disguises cloud placeholders as ordinary files for most
# processes, which hides every sync state. Ask to see them as they are.
PHCM_EXPOSE_PLACEHOLDERS = 2
ntdll.RtlSetProcessPlaceholderCompatibilityMode.argtypes = [ctypes.c_char]
ntdll.RtlSetProcessPlaceholderCompatibilityMode.restype = ctypes.c_char
ntdll.RtlQueryProcessPlaceholderCompatibilityMode.restype = ctypes.c_char
ntdll.RtlSetProcessPlaceholderCompatibilityMode(bytes([PHCM_EXPOSE_PLACEHOLDERS]))
if ntdll.RtlQueryProcessPlaceholderCompatibilityMode()[0] != PHCM_EXPOSE_PLACEHOLDERS:
    sys.exit("Could not switch this process to see cloud placeholders.")

# --- Win32 constants -------------------------------------------------------

FILE_READ_ATTRIBUTES = 0x80
FILE_SHARE_ALL = 0x1 | 0x2 | 0x4
OPEN_EXISTING = 3
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000  # needed to open folders
INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
FILE_ATTRIBUTE_TAG_INFO_CLASS = 9  # FileAttributeTagInfo
ERROR_MORE_DATA_HR = 0x800700EA - (1 << 32)

ATTRIBUTE_NAMES = {
    0x1: "READONLY",
    0x2: "HIDDEN",
    0x4: "SYSTEM",
    0x10: "DIRECTORY",
    0x20: "ARCHIVE",
    0x200: "SPARSE",
    0x400: "REPARSE_POINT",
    0x1000: "OFFLINE",
    0x40000: "RECALL_ON_OPEN",
    0x80000: "PINNED",
    0x100000: "UNPINNED",
    0x400000: "RECALL_ON_DATA_ACCESS",
}

# CF_PLACEHOLDER_STATE flags
PH_PLACEHOLDER = 0x1
PH_SYNC_ROOT = 0x2
PH_ESSENTIAL_PROP_PRESENT = 0x4
PH_IN_SYNC = 0x8
PH_PARTIAL = 0x10
PH_PARTIALLY_ON_DISK = 0x20
PH_INVALID = 0xFFFFFFFF
PLACEHOLDER_STATE_NAMES = {
    PH_PLACEHOLDER: "PLACEHOLDER",
    PH_SYNC_ROOT: "SYNC_ROOT",
    PH_ESSENTIAL_PROP_PRESENT: "ESSENTIAL_PROP_PRESENT",
    PH_IN_SYNC: "IN_SYNC",
    PH_PARTIAL: "PARTIAL",
    PH_PARTIALLY_ON_DISK: "PARTIALLY_ON_DISK",
}

PIN_STATES = {0: "UNSPECIFIED", 1: "PINNED", 2: "UNPINNED", 3: "EXCLUDED", 4: "INHERIT"}
IN_SYNC_STATES = {0: "NOT_IN_SYNC", 1: "IN_SYNC"}

PROVIDER_STATUS = {
    0x0: "DISCONNECTED",
    0x1: "IDLE",
    0x2: "POPULATE_NAMESPACE",
    0x4: "POPULATE_METADATA",
    0x8: "POPULATE_CONTENT",
    0x10: "SYNC_INCREMENTAL",
    0x20: "SYNC_FULL",
    0x40: "CONNECTIVITY_LOST",
    0xFFFFFFFE: "TERMINATED",
    0xFFFFFFFF: "ERROR",
}

# --- Structures --------------------------------------------------------------


class FILE_ATTRIBUTE_TAG_INFO(ctypes.Structure):
    _fields_ = [("FileAttributes", wintypes.DWORD), ("ReparseTag", wintypes.DWORD)]


class CF_SYNC_ROOT_PROVIDER_INFO(ctypes.Structure):
    _fields_ = [
        ("ProviderStatus", wintypes.DWORD),
        ("ProviderName", wintypes.WCHAR * 256),
        ("ProviderVersion", wintypes.WCHAR * 256),
    ]


class CF_PLACEHOLDER_BASIC_INFO(ctypes.Structure):
    _fields_ = [
        ("PinState", wintypes.DWORD),
        ("InSyncState", wintypes.DWORD),
        ("FileId", ctypes.c_longlong),
        ("SyncRootFileId", ctypes.c_longlong),
        ("FileIdentityLength", wintypes.ULONG),
        # FileIdentity bytes follow; not needed here.
    ]


# --- Function prototypes -----------------------------------------------------

kernel32.CreateFileW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
]
kernel32.CreateFileW.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.GetFileInformationByHandleEx.argtypes = [
    wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
]
kernel32.GetFileInformationByHandleEx.restype = wintypes.BOOL

cldapi.CfGetPlaceholderStateFromFileInfo.argtypes = [wintypes.LPVOID, ctypes.c_int]
cldapi.CfGetPlaceholderStateFromFileInfo.restype = wintypes.DWORD
cldapi.CfGetPlaceholderInfo.argtypes = [
    wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
cldapi.CfGetPlaceholderInfo.restype = ctypes.c_long  # HRESULT
cldapi.CfGetSyncRootInfoByPath.argtypes = [
    wintypes.LPCWSTR, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
cldapi.CfGetSyncRootInfoByPath.restype = ctypes.c_long  # HRESULT


# --- Queries -------------------------------------------------------------------


def flag_names(value, names):
    return [name for bit, name in names.items() if value & bit]


def sync_root_provider(path):
    """Return (name, version, status) of the sync root holding path, or None."""
    buf = ctypes.create_string_buffer(4096)
    returned = wintypes.DWORD(0)
    hr = cldapi.CfGetSyncRootInfoByPath(
        path, 2, buf, len(buf), ctypes.byref(returned)
    )  # 2 = CF_SYNC_ROOT_INFO_PROVIDER (0 = BASIC, 1 = STANDARD)
    if hr < 0:
        return None
    info = CF_SYNC_ROOT_PROVIDER_INFO.from_buffer_copy(
        buf.raw[: ctypes.sizeof(CF_SYNC_ROOT_PROVIDER_INFO)]
    )
    status = PROVIDER_STATUS.get(info.ProviderStatus, hex(info.ProviderStatus))
    return info.ProviderName, info.ProviderVersion, status


def inspect(path):
    """Read the cloud sync state of one file or folder."""
    path = os.path.abspath(path)
    result = {"path": path}
    handle = kernel32.CreateFileW(
        path, FILE_READ_ATTRIBUTES, FILE_SHARE_ALL, None, OPEN_EXISTING,
        FILE_FLAG_BACKUP_SEMANTICS, None,
    )
    if handle == INVALID_HANDLE_VALUE:
        result["verdict"] = "ERROR"
        result["error"] = f"cannot open (Win32 error {ctypes.get_last_error()})"
        return result
    try:
        tag_info = FILE_ATTRIBUTE_TAG_INFO()
        if not kernel32.GetFileInformationByHandleEx(
            handle, FILE_ATTRIBUTE_TAG_INFO_CLASS,
            ctypes.byref(tag_info), ctypes.sizeof(tag_info),
        ):
            result["verdict"] = "ERROR"
            result["error"] = f"attribute read failed (Win32 error {ctypes.get_last_error()})"
            return result
        result["attributes"] = flag_names(tag_info.FileAttributes, ATTRIBUTE_NAMES)

        state = cldapi.CfGetPlaceholderStateFromFileInfo(
            ctypes.byref(tag_info), FILE_ATTRIBUTE_TAG_INFO_CLASS
        )
        result["placeholder_state"] = (
            ["INVALID"] if state == PH_INVALID
            else flag_names(state, PLACEHOLDER_STATE_NAMES) or ["NONE"]
        )

        in_sync_basic = None
        if state != PH_INVALID and state & PH_PLACEHOLDER:
            buf = ctypes.create_string_buffer(4096)
            returned = wintypes.DWORD(0)
            hr = cldapi.CfGetPlaceholderInfo(
                handle, 0, buf, len(buf), ctypes.byref(returned)
            )  # 0 = CF_PLACEHOLDER_INFO_BASIC
            if hr >= 0 or hr == ERROR_MORE_DATA_HR:
                basic = CF_PLACEHOLDER_BASIC_INFO.from_buffer_copy(
                    buf.raw[: ctypes.sizeof(CF_PLACEHOLDER_BASIC_INFO)]
                )
                result["pin_state"] = PIN_STATES.get(basic.PinState, basic.PinState)
                result["in_sync_state"] = IN_SYNC_STATES.get(basic.InSyncState, basic.InSyncState)
                in_sync_basic = basic.InSyncState == 1
            else:
                result["placeholder_info_error"] = hex(hr & 0xFFFFFFFF)
    finally:
        kernel32.CloseHandle(handle)

    provider = sync_root_provider(path)
    if provider:
        result["provider"] = f"{provider[0]} {provider[1]}".strip()
        result["provider_status"] = provider[2]

    # Verdict
    if not provider:
        result["verdict"] = "NOT IN A CLOUD FOLDER"
    elif state == PH_INVALID or not state & PH_PLACEHOLDER:
        # Inside OneDrive but not yet converted to a cloud file: OneDrive
        # hasn't picked it up, so it can't have uploaded it.
        result["verdict"] = "NOT SYNCED"
    else:
        in_sync = bool(state & PH_IN_SYNC)
        if in_sync_basic is not None and in_sync_basic != in_sync:
            result["note"] = "state flag and placeholder info disagree"
            in_sync = in_sync and in_sync_basic
        result["verdict"] = "SYNCED" if in_sync else "NOT SYNCED"
    return result


def describe(result):
    lines = [f"{result['verdict']:<22} {result['path']}"]
    for key in (
        "error", "attributes", "placeholder_state", "pin_state", "in_sync_state",
        "placeholder_info_error", "provider", "provider_status", "note",
    ):
        if key in result:
            value = result[key]
            if isinstance(value, list):
                value = ", ".join(value) or "-"
            lines.append(f"    {key:<22} {value}")
    return "\n".join(lines)


# --- Commands ------------------------------------------------------------------


def cmd_check(paths):
    for path in paths:
        print(describe(inspect(path)))
    return 0


def cmd_watch(path, interval):
    print(f"Watching {os.path.abspath(path)} every {interval}s. Ctrl+C to stop.")
    last = None
    try:
        while True:
            result = inspect(path)
            key = (result["verdict"], result.get("provider_status"), tuple(result.get("placeholder_state", [])))
            if key != last:
                print(time.strftime("%H:%M:%S"), describe(result))
                last = key
            time.sleep(interval)
    except KeyboardInterrupt:
        return 0


def wait_for(path, wanted, timeout, started):
    """Poll until the verdict equals wanted. Return seconds taken, or None."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if inspect(path)["verdict"] == wanted:
            return time.monotonic() - started
        time.sleep(0.5)
    return None


def write_and_measure(path, mode, text, label, timeout):
    """Write to path, then report the state right away and the time to sync."""
    started = time.monotonic()
    with open(path, mode, encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    first = inspect(path)
    print(f"  {label}: right after writing -> {first['verdict']}")
    synced_after = wait_for(path, "SYNCED", timeout, started)
    if synced_after is None:
        print(f"  {label}: still not SYNCED after {timeout}s")
    else:
        print(f"  {label}: SYNCED after {synced_after:.1f}s")
    return first["verdict"] == "NOT SYNCED" and synced_after is not None


def cmd_selftest(folder, timeout):
    folder = os.path.abspath(folder)
    provider = sync_root_provider(folder)
    if not provider:
        print(f"{folder} is not inside a cloud sync folder.")
        return 2
    print(f"Sync root provider: {provider[0]} {provider[1]} (status {provider[2]})")
    path = os.path.join(folder, f"_sync_probe_{uuid.uuid4().hex[:8]}.txt")
    print(f"Probe file: {path}")
    ok = True
    try:
        ok &= write_and_measure(path, "w", "probe\n", "new file", timeout)
        print(describe(inspect(path)))
        ok &= write_and_measure(path, "a", "edit\n", "edited file", timeout)
    finally:
        try:
            os.remove(path)
            print("  probe file deleted")
        except OSError as e:
            print(f"  could not delete probe file: {e}")
    print("PASS: sync state tracks local changes." if ok else "FAIL: see above.")
    return 0 if ok else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("check")
    p.add_argument("paths", nargs="+")
    p = sub.add_parser("watch")
    p.add_argument("path")
    p.add_argument("--interval", type=float, default=1.0)
    p = sub.add_parser("selftest")
    p.add_argument("folder")
    p.add_argument("--timeout", type=float, default=120.0)
    args = parser.parse_args()
    if args.command == "check":
        return cmd_check(args.paths)
    if args.command == "watch":
        return cmd_watch(args.path, args.interval)
    return cmd_selftest(args.folder, args.timeout)


if __name__ == "__main__":
    sys.exit(main())
