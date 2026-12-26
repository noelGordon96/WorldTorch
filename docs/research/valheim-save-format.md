# Valheim save format (1.0) and log lines

What the app relies on about how Valheim saves a world and what it logs. Found on 2026-12-24 from a solo test world, this PC's own Valheim folders, and Valheim's `Player.log`. The profile that uses it is [`profiles/valheim.toml`](../../profiles/valheim.toml).

## A world is a folder

Since the 1.0 update a local world is a folder, `worlds_local\<world name>\`, under `%USERPROFILE%\AppData\LocalLow\IronGate\Valheim\`. A small test world held 8 files (about 0.9 MB):

| File | Size | What it is |
| --- | --- | --- |
| `_main.<N>.fwl2` | ~110 B | World metadata (name, seed, version). Also holds the Steam account that created it, so a real world is personal data and stays out of the repo. |
| `_main.<N>.db2` | ~146 KB | World data |
| `_main.<N>.chunks` | ~50 B | Chunk index |
| `_main.<N>.ok` | 4 B | Save marker: bytes `2a 00 00 00` (42, the same version number as in `.fwl2`) |
| `<x>_<y>__<a>_<b>.chunk` | 18–350 KB each | Map chunks (4 in the test world) |

- **The file names change between saves.** `<N>` is a save counter that goes up with every save, and chunk names carry their own revision numbers. A finished save leaves exactly one `_main` set. So the app treats the world as the whole folder and mirrors it (removes files the new version doesn't have).
- **Minimap cache:** a world folder can also hold `cacheMinimapBiome`, `cacheMinimapHeight`, `cacheMinimapMask` and `cacheMinimapMeta`. They're rebuilt by the game and specific to the PC, so they aren't copied. A cloud world's `worlds_local` folder can hold only these.
- **Leftovers to ignore:** `<world>_backup_auto-YYYYMMDD-HHMMSS` sibling folders (Valheim's own backups), old-format `<world>.fwl.old` / `<world>.db.old` files and `<world>_*TexCache` files in `worlds_local`, and the old `worlds\` folder.
- **Still unconfirmed:** that `.ok` is written last and only after a complete save. The log's save order (below) points that way. The app doesn't rely on it alone: it also waits until the files stop changing and requires exactly one of each `_main` file.

## How big a world gets

Measured on 2026-12-25 from TheNewWorld, a long-played world on this PC, by reading file sizes only. Its full copy is a Steam cloud world (`<Steam>\userdata\<account ID>\892970\remote\worlds\TheNewWorld\`); its `worlds_local` folder holds only the minimap cache.

| | Test world | TheNewWorld |
| --- | --- | --- |
| Files | 8 | 69: 64 map chunks and one `_main` set (save 9) |
| Whole world | about 0.9 MB | 41.29 MB (43,291,607 bytes) |
| Largest single file | about 350 KB, a map chunk | 2.61 MB (2,733,175 bytes), a map chunk |
| `_main.<N>.db2` | about 146 KB | 0.18 MB (186,456 bytes) |

- **Map chunks are nearly all of a world's size.** In TheNewWorld about 15 chunks were over 1 MB each; the `.db2` world data stays small.
- **The minimap cache** in `worlds_local\TheNewWorld` was 4.24 MB in 4 files, the largest `cacheMinimapHeight` at 3.67 MB. It's never copied, but it's on the player's PC.
- **Shared storage:** every put-back moves the previous save into `backups\` as a full copy, and five are kept by default, so a world this size could take roughly 250 MB of the group's storage (six copies; an estimate). Each player's snapshot from play adds up to one more copy each.

## Cloud worlds

A Steam cloud world isn't in `worlds_local`. It lives in Steam's folder, `<Steam>\userdata\<account ID>\892970\remote\worlds\<world name>\`, with the same file layout. Steam's install folder is in the registry at `HKCU\Software\Valve\Steam`, value `SteamPath`. Valheim's own menu can move a world between cloud and local.

In the solo test the first try was a cloud world, so nothing was in the save folder and put-back failed. The app now looks for `remote\worlds\<world name>` under every Steam account on the PC before launching. It stops you if that's the world's only copy, and otherwise reminds you to pick the local world.

## Log lines

`Player.log` is in `%USERPROFILE%\AppData\LocalLow\IronGate\Valheim\`. When Valheim starts it moves the previous log to `Player-prev.log` and starts a new one. Lines start with a local timestamp, `MM/DD/YYYY HH:MM:SS: `.

| Line | Meaning |
| --- | --- |
| `Starting music menu` | Main menu reached |
| `Loading main scene` | Entering a world |
| `ZNet.LoadWorld: <name> (<name>), save number <N>` | A world loaded. The app watches for this. |
| `World save (1/5) ...` to `World save (5/5) done. Total time [...]` | A save. About 1.5 s for the test world. Order: chunks, then the `_main` `.chunks`, `.db2`, `.fwl2`, `.ok`. |
| `Cloud Save: <bytes>. /worlds/<name>/_main.<N>.ok` | The world being saved is a cloud world |
| `Shutting down` | Leaving the world. The world is saved again right after. |
| `ZNet Shutdown` | The loaded world is closing, about a second after `Shutting down` and just before the final world save. Doesn't name the world. The app watches for this. Then `ZNet OnDestroy`, `Net scene destroyed`, and `Starting music menu` once back at the menu. |
| `Copying world into cloud succeeded.` | A cloud world was uploaded |

At start the log also lists "All files in local storage save data:" and "All files in platform save data:", followed by lines like `worlds/<name>/<chunk>.chunk (<size>)`.

The app uses the `ZNet.LoadWorld` line: if a world other than the shared one loads while the game is running, the shared world has already been saved on the way out, so it's put back and released. The pattern matches the name written twice, so names with brackets work. If Valheim changes this line, the hidden `release` command does the same job by hand.

The app also uses `ZNet Shutdown`: if it follows the shared world loading, the player has left the shared world (back to the main menu) without loading another. The app keeps the world claimed and records the time on the claim, so others see how long ago they left; loading the shared world again clears it. Seen on 2026-12-24 both when logging out to the main menu and when quitting straight to the desktop from inside the world. When quitting to the desktop the order is `Game - OnApplicationQuit`, `Shutting down`, `ZNet Shutdown`, then the final world save. Noel's in-game test passed: logging out kept the world with the time stamped, reloading cleared it, and quitting put the world back. Not yet checked: whether joining another player's server logs `ZNet Shutdown` on disconnect. That's harmless either way, because the app only counts it right after the shared world loaded.

## Server or single player

The `ZNet.LoadWorld` line is the same either way. Starting a world as a server adds lines about 10 s later, once the player is in the world. Compared on 2026-12-24: one server session (TestWorld2, crossplay on, password set) against five single-player world loads the same day (TestWorld2 four times, another world once). None of the lines below appeared in any single-player load.

| Line (server start, crossplay on) | Notes |
| --- | --- |
| `Registering lobby` | First sign. Doesn't name the world. |
| `New session server "<name>" that has join code , now 1 player(s)` | Names the world. |
| `Register PlayFab server "<name>"`, then `Opened PlayFab server` | Crossplay matchmaking. |
| `Lobby was created k_EResultOK <lobby ID> error:False` | |
| `Session "<name>" registered with join code <code>` | Crossplay join code. Was registered again mid-session with a new code (`Created new join code <code> for session "<name>"`). |
| `ZPlayFabMatchmaking::UnregisterServer - unregistering server now. State: Active` | When the world closes. |

- **Single player** logs no server lines. At close it logs the same unregister line, but with `State: Uninitialized`.
- **The password isn't logged.** The join codes are, but they only last for the session. The lines also carry PlayFab network and lobby IDs and connection strings; don't copy those into docs.
- **Best signal during play:** `New session server "<name>"`. It names the world, so it can be matched against the shared world like `ZNet.LoadWorld`. Afterwards, `State: Active` versus `State: Uninitialized` on the unregister line tells the two apart, but too late for a reminder.
- **Still open:** this was one server session, with crossplay on. The PlayFab and join-code lines are probably crossplay only. A server started with crossplay off may still log `Registering lobby` and `New session server`; Noel plans to test that.
- **Startup line that doesn't help:** `Platform doesn't implement matchmaking! Don't initialize matchmaking manager.` is logged at every start, before any world is picked.
