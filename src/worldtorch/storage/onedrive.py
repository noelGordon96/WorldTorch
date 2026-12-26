"""OneDrive storage provider."""

from pathlib import Path

from . import cloud_files
from .base import FileSyncState, ProviderStatus, StorageProvider

_PLACEHOLDER_TO_FILE_STATE = {
    cloud_files.PlaceholderSyncState.IN_SYNC: FileSyncState.SYNCED,
    cloud_files.PlaceholderSyncState.NOT_IN_SYNC: FileSyncState.NOT_SYNCED,
    # Inside OneDrive but not yet a cloud file: OneDrive hasn't picked it up,
    # so it can't have uploaded it.
    cloud_files.PlaceholderSyncState.NOT_A_PLACEHOLDER: FileSyncState.NOT_SYNCED,
    cloud_files.PlaceholderSyncState.MISSING: FileSyncState.MISSING,
}

# Raw CF_SYNC_PROVIDER_STATUS codes. The activity values (idle, populating,
# syncing) are bit flags and can be combined. Observed: OneDrive reports
# DISCONNECTED (0) while paused, and stays IDLE with the network unplugged.
# TERMINATED and ERROR are untested.
_STATUS_DISCONNECTED = 0x0
_STATUS_ACTIVITY_FLAGS = 0x1 | 0x2 | 0x4 | 0x8 | 0x10 | 0x20
_STATUS_CONNECTIVITY_LOST = 0x40
_STATUS_NOT_RUNNING = {0xFFFFFFFE, 0xFFFFFFFF}  # TERMINATED, ERROR


class OneDriveProvider(StorageProvider):
    display_name = "OneDrive"

    def _owning_provider(self, path):
        provider = cloud_files.read_sync_root_provider(path)
        if provider is None or not provider.name.startswith("OneDrive"):
            return None
        return provider

    def file_sync_state(self, path):
        path = Path(path)
        state = cloud_files.read_placeholder_sync_state(path)
        if state is cloud_files.PlaceholderSyncState.MISSING:
            return FileSyncState.MISSING
        if self._owning_provider(path) is None:
            return FileSyncState.OUTSIDE_PROVIDER
        return _PLACEHOLDER_TO_FILE_STATE[state]

    def provider_status(self, folder):
        provider = self._owning_provider(Path(folder))
        if provider is None:
            return ProviderStatus.OUTSIDE_PROVIDER
        code = provider.status_code
        if code in _STATUS_NOT_RUNNING:
            return ProviderStatus.NOT_RUNNING
        if code == _STATUS_DISCONNECTED or code & _STATUS_CONNECTIVITY_LOST:
            return ProviderStatus.PAUSED
        if code & _STATUS_ACTIVITY_FLAGS and not code & ~_STATUS_ACTIVITY_FLAGS:
            return ProviderStatus.READY
        return ProviderStatus.UNKNOWN

    def raw_provider_status(self, folder):
        """The client's own status text and code, for diagnostics."""
        provider = self._owning_provider(Path(folder))
        if provider is None:
            return None
        return f"{provider.status} ({provider.status_code:#x})"

    def find_conflicted_copies(self, folder, expected_names):
        """OneDrive keeps both versions and renames one "<name>-<COMPUTER>.<ext>"
        (sometimes with a further "-<n>"), instead of merging."""
        folder = Path(folder)
        if not folder.is_dir():
            return []
        expected = {name.lower() for name in expected_names}
        patterns = [
            (Path(name).stem.lower() + "-", Path(name).suffix.lower())
            for name in expected_names
        ]
        conflicted = []
        for entry in folder.iterdir():
            name = entry.name.lower()
            if name in expected:
                continue
            for prefix, suffix in patterns:
                if name.startswith(prefix) and name.endswith(suffix) and len(name) > len(prefix) + len(suffix):
                    conflicted.append(entry)
                    break
        return sorted(conflicted)
