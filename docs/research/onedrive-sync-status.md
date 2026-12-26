# Reading OneDrive sync status from Python

**Question:** Can the launcher tell, per file, whether OneDrive has synced it? The claim sequence depends on this ("confirm this computer is online and OneDrive reports it synced").

**Answer:** Yes, using only the standard library. It can detect a paused OneDrive directly. It can't detect being offline from OneDrive's status, but a file's own sync state catches it.

Tested December 2026 on Windows 10 (19045), OneDrive Personal 26.228.1122.0003, Python 3.14.11, wired network. Test script: [`spikes/onedrive_sync_check.py`](../../spikes/onedrive_sync_check.py).

## How it works

Windows tracks each cloud file's state through the Cloud Files API (`cldapi.dll`). Explorer's cloud and checkmark icons use the same state. Python reaches it with `ctypes`:

- **Per-file state:** open the file with `FILE_READ_ATTRIBUTES`, read its attributes with `GetFileInformationByHandleEx(FileAttributeTagInfo)`, then call `CfGetPlaceholderStateFromFileInfo`. The `IN_SYNC` flag means OneDrive has uploaded this PC's version. `CfGetPlaceholderInfo` (basic info) returns the same in-sync value.
- **A file OneDrive hasn't picked up yet** (brand new) isn't a placeholder at all. Inside a OneDrive folder, treat that as not synced.
- **Client status:** `CfGetSyncRootInfoByPath` with info class `2` (provider) returns the client's name ("OneDrive - Personal"), its version, and a status such as `IDLE` or `DISCONNECTED`.

## Gotchas

1. **Windows hides cloud files from most programs by default.** Python sees every OneDrive file as a plain file with no sync state, and the sync-root lookup appears to fail. Call `RtlSetProcessPlaceholderCompatibilityMode(PHCM_EXPOSE_PLACEHOLDERS)` from `ntdll` once at startup. The first test run returned "not in a cloud folder" for everything until this was added.
2. **Info class numbering:** `CF_SYNC_ROOT_INFO_CLASS` is `BASIC = 0`, `STANDARD = 1`, `PROVIDER = 2`. Using `1` returns a different structure and gives a garbled name and status.
3. **The client status is a set of bit flags.** The activity values (idle, populating, syncing) can be combined, so a combined value isn't an error. Map it by flags, not by exact value. Once, right after a new world folder was created, the app reported the status as unrecognised, probably a combined value. The next read was IDLE.
4. **Synced means uploaded, not up to date.** `IN_SYNC` says this PC's version reached the cloud. It doesn't say this PC has received everyone else's changes. Files that were already synced kept reading synced while the PC was offline.
5. **A file that just changed can't always be replaced right away.** Writing a claim twice within a few seconds (once to record a new save version, once to release) failed the second time: `os.replace` onto the claim file raised "Access is denied" (WinError 5). The likely cause is OneDrive still holding the file open from the first write while it uploaded it. The app now retries the replace for up to about 10 seconds. Seen once, December 2026, during the save-copying test.
6. **OneDrive marks the folders it syncs read-only, and Windows then won't delete them.** About 5–7 s after a folder is created inside OneDrive, it gets the read-only attribute (files don't). Python's `shutil.rmtree` then deletes the files but fails on the folder with "Access is denied" (WinError 5). This broke the put-back in Noel's second Valheim test: clearing the snapshot folder failed after the world had already been copied into `save/`. Clearing the attribute (`os.chmod(path, stat.S_IWRITE)`) and retrying works; the app removes folders that way now. Reproduced December 2026 with a throwaway folder, then confirmed fixed with a full put-back after a snapshot, on real OneDrive.
7. **A claim can take more than 2 minutes to upload while OneDrive is busy.** Right after importing a world (a few MB of new files), the next claim didn't read SYNCED within the app's 120 s limit, so the session refused to start; a retry 10 s later claimed normally. Seen once, December 2026.

## Results

### Normal operation

A new file read NOT SYNCED right after writing and SYNCED about 3 s later. Edits went NOT SYNCED, then SYNCED, in about 1–3 s. One first upload took 12.6 s.

### OneDrive paused, then resumed (about 23 s)

- The client status changed `IDLE` → `DISCONNECTED` on pause, and back to `IDLE` on resume.
- An edit made while paused stayed NOT SYNCED until resume, and synced about 8 s after the status returned to `IDLE`.

### Network cable unplugged (about 36 s)

- The client status **stayed `IDLE` throughout**. It never reported `DISCONNECTED` or `CONNECTIVITY_LOST`.
- An edit made while unplugged stayed NOT SYNCED for the whole outage and synced about 6 s after reconnecting.
- A separate ~5 s pull left no trace, because no edit happened during it (the test edited every 30 s). That's expected, not a failure: a short outage only shows up if something is waiting to upload.

## What this means for the design

- **The claim sequence works as designed.** Write the claim, then require the claim file itself to read SYNCED before treating the lock as held. That one check covers paused, offline, and slow cases alike, because the claim can't sync without a working connection.
- **The client status can't answer "is this PC online?"** Use it only for a friendlier message ("OneDrive is paused"). If the app needs to know it's offline before writing a claim, that needs a separate check.
- **The heartbeat and conflict checks should use the same per-file reading** after touching the player's own claim. A heartbeat that stays NOT SYNCED means this PC has lost its connection mid-session.
- **Don't compare clocks between PCs.** The test PC's clock was about a minute off. Stale-claim detection shouldn't compare a claim's written time with the reader's clock. Judge staleness by whether the claim keeps changing, measured on the reader's own clock.

## Not tested

- OneDrive signed out, or the OneDrive app not running.
- Conflicted copies (how they appear and what state they read).
- OneDrive for Business, and Dropbox (a separate provider with its own sync check).
- Windows 11.
