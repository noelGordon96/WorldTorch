# Starting one packaged exe from another (PyInstaller one-file)

## The problem

Updating 0.1.0 to 0.2.0, the relaunched 0.2.0 exe crashed with
`ModuleNotFoundError: No module named '_socket'`, plus a warning that a
`_MEI…` temp folder couldn't be removed. Started by hand, 0.2.0 worked.

A one-file exe unpacks itself to a `%TEMP%\_MEI…` folder and sets
environment variables (`_PYI_ARCHIVE_FILE`, `_PYI_APPLICATION_HOME_DIR`,
`_PYI_PARENT_PROCESS_LEVEL`, …) for its own child process. A process it
starts inherits them. The updater puts the new exe at the same path the old
one ran from, so `_PYI_ARCHIVE_FILE` names the new exe itself: it takes
itself for the old exe's child and loads its files from the old exe's temp
folder. The old exe deletes that folder as it exits, and the new exe's next
import fails.

## Test (December 28, 2026, PyInstaller 6.22.3, Python 3.14, Windows 10)

Throwaway one-file exes, built in a scratch folder (not kept):

- A "parent" that does what the updater does: moves its own exe aside,
  copies a "new build" to the same path, starts it, and exits at once.
- A "child" (the new build) that prints its temp folder, waits 5 seconds
  (the parent exits meanwhile), then imports `socket`.

| How the parent starts the child | Result |
|---|---|
| Plain `subprocess.Popen`, inheriting the environment (the 0.2.0 code) | Used the parent's temp folder; `No module named '_socket'` |
| `installation.launch` (clean environment) | Unpacked its own temp folder; `socket` imported |

Two earlier tries didn't reproduce it: a child at a different path than the
parent, and a child that imported `socket` before the parent exited.

## The fix (0.2.1)

`installation.launch` passes `installation.clean_launch_environment()`:
the environment without `_PYI_*` (and `_MEIPASS2`, from older PyInstaller
versions), plus `PYINSTALLER_RESET_ENVIRONMENT=1`, which the bootloader in
PyInstaller 6.9 and later reads as "start fresh". Every relaunch goes through
`launch`: after an update, after installing from elsewhere, and starting the
uninstaller.

The bug is in the old exe's relaunch code, so updating from 0.1.0 or 0.2.0
still shows it once. The fix is first exercised updating 0.2.1 to a later
version.
