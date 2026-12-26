"""Read sync state from the Windows Cloud Files API (cldapi.dll).

This is the per-file state Explorer uses for its cloud and checkmark icons.
Any sync client built on the Cloud Files API (OneDrive, and current Dropbox)
reports through it. See docs/research/onedrive-sync-status.md.
"""

import ctypes
import os
import sys
from ctypes import wintypes
from dataclasses import dataclass
from enum import Enum

if sys.platform != "win32":
    raise ImportError("The Cloud Files API is only available on Windows.")

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_cloud_files_api = ctypes.WinDLL("cldapi")
_ntdll = ctypes.WinDLL("ntdll")

# --- Make cloud placeholders visible to this process --------------------------
# Windows disguises placeholders as ordinary files for most processes, which
# hides every sync state. This switch is per process and must happen first.

_EXPOSE_PLACEHOLDERS = 2  # PHCM_EXPOSE_PLACEHOLDERS
_ntdll.RtlSetProcessPlaceholderCompatibilityMode.argtypes = [ctypes.c_char]
_ntdll.RtlSetProcessPlaceholderCompatibilityMode.restype = ctypes.c_char
_ntdll.RtlQueryProcessPlaceholderCompatibilityMode.restype = ctypes.c_char
_ntdll.RtlSetProcessPlaceholderCompatibilityMode(bytes([_EXPOSE_PLACEHOLDERS]))
if _ntdll.RtlQueryProcessPlaceholderCompatibilityMode()[0] != _EXPOSE_PLACEHOLDERS:
    raise RuntimeError("Could not make cloud placeholders visible to this process.")

# --- Win32 and Cloud Files constants ----------------------------------------------

_FILE_READ_ATTRIBUTES = 0x80
_FILE_SHARE_ALL = 0x1 | 0x2 | 0x4
_OPEN_EXISTING = 3
_FILE_FLAG_BACKUP_SEMANTICS = 0x02000000  # needed to open folders
_INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
_FILE_ATTRIBUTE_TAG_INFO_CLASS = 9

_PLACEHOLDER_STATE_PLACEHOLDER = 0x1
_PLACEHOLDER_STATE_IN_SYNC = 0x8
_PLACEHOLDER_STATE_INVALID = 0xFFFFFFFF

_SYNC_ROOT_INFO_PROVIDER = 2  # CF_SYNC_ROOT_INFO_CLASS: BASIC=0, STANDARD=1, PROVIDER=2

_PROVIDER_STATUS_NAMES = {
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


class _FileAttributeTagInfo(ctypes.Structure):
    _fields_ = [("FileAttributes", wintypes.DWORD), ("ReparseTag", wintypes.DWORD)]


class _SyncRootProviderInfo(ctypes.Structure):
    _fields_ = [
        ("ProviderStatus", wintypes.DWORD),
        ("ProviderName", wintypes.WCHAR * 256),
        ("ProviderVersion", wintypes.WCHAR * 256),
    ]


_kernel32.CreateFileW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
]
_kernel32.CreateFileW.restype = wintypes.HANDLE
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL
_kernel32.GetFileInformationByHandleEx.argtypes = [
    wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
]
_kernel32.GetFileInformationByHandleEx.restype = wintypes.BOOL
_cloud_files_api.CfGetPlaceholderStateFromFileInfo.argtypes = [wintypes.LPVOID, ctypes.c_int]
_cloud_files_api.CfGetPlaceholderStateFromFileInfo.restype = wintypes.DWORD
_cloud_files_api.CfGetSyncRootInfoByPath.argtypes = [
    wintypes.LPCWSTR, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
_cloud_files_api.CfGetSyncRootInfoByPath.restype = ctypes.c_long  # HRESULT


class PlaceholderSyncState(Enum):
    """Sync state of one file or folder, as the Cloud Files API reports it."""

    IN_SYNC = "in sync"
    NOT_IN_SYNC = "not in sync"
    NOT_A_PLACEHOLDER = "not a placeholder"  # not (yet) a cloud file
    MISSING = "missing"


@dataclass(frozen=True)
class SyncRootProvider:
    """The sync client that owns a folder, and what it says about itself."""

    name: str
    version: str
    status: str  # one of _PROVIDER_STATUS_NAMES' values, or a hex code
    status_code: int  # raw CF_SYNC_PROVIDER_STATUS; the activity values are bit flags


def read_placeholder_sync_state(path):
    """Return the PlaceholderSyncState of a file or folder."""
    path = os.fspath(path)
    handle = _kernel32.CreateFileW(
        path, _FILE_READ_ATTRIBUTES, _FILE_SHARE_ALL, None, _OPEN_EXISTING,
        _FILE_FLAG_BACKUP_SEMANTICS, None,
    )
    if handle == _INVALID_HANDLE_VALUE:
        error_code = ctypes.get_last_error()
        if error_code in (2, 3):  # file or path not found
            return PlaceholderSyncState.MISSING
        raise ctypes.WinError(error_code)
    try:
        tag_info = _FileAttributeTagInfo()
        if not _kernel32.GetFileInformationByHandleEx(
            handle, _FILE_ATTRIBUTE_TAG_INFO_CLASS,
            ctypes.byref(tag_info), ctypes.sizeof(tag_info),
        ):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        _kernel32.CloseHandle(handle)

    state = _cloud_files_api.CfGetPlaceholderStateFromFileInfo(
        ctypes.byref(tag_info), _FILE_ATTRIBUTE_TAG_INFO_CLASS
    )
    if state == _PLACEHOLDER_STATE_INVALID or not state & _PLACEHOLDER_STATE_PLACEHOLDER:
        return PlaceholderSyncState.NOT_A_PLACEHOLDER
    if state & _PLACEHOLDER_STATE_IN_SYNC:
        return PlaceholderSyncState.IN_SYNC
    return PlaceholderSyncState.NOT_IN_SYNC


def read_sync_root_provider(path):
    """Return the SyncRootProvider for the sync root holding path, or None."""
    buffer = ctypes.create_string_buffer(4096)
    returned_length = wintypes.DWORD(0)
    result = _cloud_files_api.CfGetSyncRootInfoByPath(
        os.fspath(path), _SYNC_ROOT_INFO_PROVIDER, buffer, len(buffer),
        ctypes.byref(returned_length),
    )
    if result < 0:
        return None
    info = _SyncRootProviderInfo.from_buffer_copy(
        buffer.raw[: ctypes.sizeof(_SyncRootProviderInfo)]
    )
    status = _PROVIDER_STATUS_NAMES.get(info.ProviderStatus, hex(info.ProviderStatus))
    return SyncRootProvider(info.ProviderName, info.ProviderVersion, status, info.ProviderStatus)
