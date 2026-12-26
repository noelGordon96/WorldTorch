"""Storage provider plug-ins. OneDrive first; others later."""

from .base import FileSyncState, ProviderStatus, StorageProvider

PROVIDER_NAMES = ("onedrive",)


def get_provider(name):
    """Return the StorageProvider plug-in called name."""
    if name == "onedrive":
        from .onedrive import OneDriveProvider

        return OneDriveProvider()
    raise ValueError(f"Unknown storage provider {name!r}. Known: {', '.join(PROVIDER_NAMES)}")


__all__ = ["FileSyncState", "ProviderStatus", "StorageProvider", "PROVIDER_NAMES", "get_provider"]
