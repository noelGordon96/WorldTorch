"""What every storage provider plug-in offers.

Providers differ only in how they report sync state and how they name
conflicted copies; everything else in the app is provider-neutral.
"""

from abc import ABC, abstractmethod
from enum import Enum
from pathlib import Path


class FileSyncState(Enum):
    """Whether this PC's version of a file has reached the cloud."""

    SYNCED = "synced"
    NOT_SYNCED = "not synced"
    OUTSIDE_PROVIDER = "outside the provider's folder"
    MISSING = "missing"


class ProviderStatus(Enum):
    """What the sync client says about itself."""

    READY = "ready"
    PAUSED = "paused"
    NOT_RUNNING = "not running"
    OUTSIDE_PROVIDER = "outside the provider's folder"
    UNKNOWN = "unknown"


class StorageProvider(ABC):
    """A cloud sync service the shared world folder lives in."""

    display_name = "storage provider"

    @abstractmethod
    def file_sync_state(self, path: Path) -> FileSyncState:
        """Report whether this PC's version of path has been uploaded.

        SYNCED means uploaded. It does not mean this PC has received other
        players' latest changes.
        """

    @abstractmethod
    def provider_status(self, folder: Path) -> ProviderStatus:
        """Report the sync client's own status for the folder.

        Don't use this to decide whether the PC is online: OneDrive stays
        READY with the network unplugged. Use file_sync_state instead.
        """

    @abstractmethod
    def find_conflicted_copies(self, folder: Path, expected_names: list[str]) -> list[Path]:
        """Return files in folder that are conflicted copies of expected_names."""
