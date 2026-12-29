# Setup guide

For whoever sets up WorldTorch for a group. It covers first-time setup and the recovery commands that are deliberately left out of the app's normal help.

> The packaged exe isn't built yet. Until then, install from the repo folder once with `python -m pip install -e .`, then run the window with `python -m worldtorch.gui` and the commands below with `python -m worldtorch ...`. The window does steps 1 to 4 itself.

## Layout

A **group** is a set of friends who share worlds. Everything a group shares lives in its own **shared root** folder, named after the group and shared with those friends once:

```
WorldTorch (Weekend Crew)\     the shared root, named by whoever set the group up
    worldtorch.json             marks the folder as a group's shared root, with the group's name
    Valheim\                    a folder per game
        My World\               a folder per world (world.json, claims\, save\, backups\, world.log, ...)
    updates\                    new builds of the app, copied in by the first player to download one
    player_logs\                each player's log for the group's worlds, <player ID>.log
```

A shared root made before the app was called WorldTorch has `offline_game_server.json` instead. It still works: the app reads and writes that marker where it is and doesn't rename it, so a friend on an older build still sees the folder.

A player can belong to several groups. Each group's folder is separate, so a group only sees its own worlds; the window lists the worlds of all the player's groups together, with each card showing its group's name.

The app installs on each PC, never in a shared root: the packaged exe, `WorldTorch.exe`, copies itself to `%LOCALAPPDATA%\Programs\WorldTorch` on first run and adds a Start menu shortcut. Run again from anywhere else (say, kept in Downloads and used like a portable program), it only installs itself if it's a newer version than the installed copy. If the installed copy is the same version or newer, it just starts that, so an old download never downgrades the app. The installed copy's version is recorded next to it in `installed_version.json` when it's installed or updated; if that record is missing, the exe run from elsewhere installs itself. The uninstaller, `Uninstall WorldTorch.exe`, is kept next to it (see [Uninstalling](#uninstalling)). Each PC keeps a small config in `%APPDATA%\WorldTorch\config.json` with the player's identity (their player ID and default name) and their groups: each group's name, where its shared root is on that PC, its nickname on that PC (`nickname`, if any) and the player's name in it (`player_name`, if any), and where each game saves on that PC (`game_save_folders`, one folder per game, used for every world of that game). It also holds the App settings: `silent_update` and `game_start_timeout_minutes` (how long the window waits for the game to start, 1 to 30, 2 by default). Local backups sit next to it, and so does the app log, `worldtorch.log`, to send in when something goes wrong. A PC set up before the app was called WorldTorch has these in `%APPDATA%\OfflineGameServer`; that folder is renamed to `WorldTorch` the first time the app starts, so nothing is lost (if it can't be renamed, it's used where it is). Older builds kept the identity alone in `identity.json`; it's read and carried into `config.json` automatically. Builds with a single group kept its folder as `shared_root` in the config; that's read as one group, named from its folder (`WorldTorch (Shared)` becomes "Shared").

## Setting up a group

1. **The group, once.** Whoever sets the group up chooses **Create a group** on first run (or **Settings > Groups > Create new group** in the window later), gives it a name (say, Weekend Crew) and picks where its folder goes (their OneDrive by default, or anywhere their friends can sync). The app makes `WorldTorch (Weekend Crew)` there, with the name in its marker file. They share that folder with every player. Each friend adds it to their OneDrive (Add shortcut to My files) and chooses **Add a shared group** on first run (or **Settings > Groups > Join a group** later), picking that folder. If its name clashes with what one of their groups is called, they're asked what to call it on their PC, which becomes its nickname.
2. **Each player, once:** the app asks for the player's name on first run (or `identity create "Name"` on the command line). It's stored on that PC only. It's the player's default name; each group can have a name of its own for them (**Your player name** in Group settings), which their claims and logs in that group's worlds carry instead, from the window and the command line alike. The player ID stays the same everywhere.
3. **The world, once.** In the window, **Add world** creates it in the group you pick, as `<shared root>\<Game>\<World>`, optionally starting from a world already on this PC. On the command line: `world create "<shared root>\Valheim\My World" --name "My World" --game valheim`. Add `--import` to start from a world you already play: it's put in as the world's first save, then moved out of the game's save folder into a local backup. From then on the world is only in a player's game while they have it checked out.
4. **Each player, once per game:** every world in the shared root shows in the window by itself, ready to play; there's nothing to set up per world. Every world of a game saves to the same folder on a PC, so the launcher keeps one save folder per game. If the profile's usual folder exists on this PC, it's used without asking; otherwise the first **Play** asks where the game saves, and that answer is used for every world of that game. Adding a world in the window records the folder picked there too. On the command line: `game save-folder valheim` shows it, `--use-default` accepts the usual folder, and `--set PATH` gives another.
5. **Local worlds only.** In Valheim the world must be a local world, not a Steam cloud world. The launcher checks this before every session.

**A group's folder that's missing** at startup (renamed, the OneDrive shortcut added somewhere else, or the group's owner stopped sharing it) is reported, and the player chooses: **Find it** (pick where the folder is now), **Remove from this PC** (forget the group here; its shared folder and worlds aren't touched), or **Not now** (keep it; its worlds don't show until the folder is back, and the question comes up again next time). A group is never dropped without the player saying so, and never pointed at another group's folder: **Find it** refuses a folder another of your groups already uses, and asks first if the folder's marker file names a different group (say it was renamed for everyone). A found folder keeps the group's name. The exception is a name only guessed from the old folder's name (a group from a single-group build, whose marker file has no name): that name is guessed again from the new folder, so `WorldTorch (Shared)` gives "Shared". A marker file that names the group always wins.

**Group settings**: **Settings > Groups > (the group)** in the window opens the group's settings window: its name, a local nickname, your player name in the group, and its folder, with buttons to change the folder (pick where it is now, as with **Find it** below), open it, or forget the group on this PC. Two of your groups can't be called the same on your PC (each one's nickname, or its name if it has none), since a world's card tells them apart by it.

**A local nickname** is what the group is called on your PC only, on its cards and in the menu. Nothing changes for anyone else. Empty means it's called by its name. A group renamed "on this PC only" by a build before nicknames keeps that name as its nickname.

**Renaming a group** (its **Group name**) renames it for everyone, not while a session runs. The group keeps its place in the list. Unless the shared folder already carries the new name (in its marker file, and named `WorldTorch (<new name>)`), the app asks to confirm:

- **Rename for everyone:** the new name is written into the shared folder's marker file, and the folder is renamed to `WorldTorch (<new name>)` next to where it is, so the two always match. This PC follows it (the group points at the new folder, and its worlds are found by scanning that folder, so nothing else changes). If the folder's name changes, a warning comes with the question: every other member of the group then has to reconnect theirs. Their app says the group's folder is missing, and they pick **Find it** and choose the renamed folder; since the marker now names the group, their app takes that name. Desktop shortcuts to the group's worlds keep working (they find each world by its ID); ones made before that, which name the folder, need making again. Renaming the folder is refused while anyone has one of the group's worlds (or one is in maintenance), or if a folder with the new name is already there. OneDrive refuses some folder renames; if it does, the marker keeps its old name and nothing changes, and you can rename the folder in File Explorer or on OneDrive's website, pick it with **Find it**, and rename the group again. If the folder is already named to match, only the marker changes and nobody needs to reconnect.

A name no folder can have (only characters Windows doesn't allow in folder names) can't be the group's name; give it a nickname instead.

**Forgetting a group** on one PC: **Forget group on this PC** in its settings window, after a confirmation, and not while a session runs. The group leaves that PC's list and its worlds stop showing. Its shared folder and its worlds are left alone, so joining the group again later (**Settings > Groups > Join a group**) brings everything back. The other players keep the group.

## App settings

**Settings > App settings** in the window:

- **Default player name:** your name in every group that has no name of its own for you. Clicking your name at the top of the window opens App settings.
- **Updates:** whether they install without asking (`silent_update`, below).
- **Game launch timeout:** how long the window waits for the game to start before offering to put the world back (1 to 30 minutes, 2 by default). It applies from the next session.
- **Open install folder**, **Open settings folder** and **Open log:** where the app is installed (`%LOCALAPPDATA%\Programs\WorldTorch`; grayed out when running from source), where its config is kept (`%APPDATA%\WorldTorch`), and the app log in it, to send in when something goes wrong.
- **The version** of the app.
- **Uninstall:** closes WorldTorch and opens the uninstaller (see [Uninstalling](#uninstalling)). Only the installed app has it; running from source it's grayed out. Not while a session runs.

## Uninstalling

The uninstaller, `Uninstall WorldTorch.exe`, is a copy of the app kept next to `WorldTorch.exe` in `%LOCALAPPDATA%\Programs\WorldTorch`; the installed app puts it there, and refreshes it after each install or update, every time it starts. Run under that name, the app opens only the uninstaller. Open it from **Settings > App settings > Uninstall** (which closes WorldTorch first) or straight from the install folder. From source, `python -m worldtorch.gui --uninstall` opens it, and it removes the installed copy.

- **It only affects this PC.** It removes the app (`WorldTorch.exe`, its installed version record and any leftovers from updates), the shortcuts it made (world shortcuts on the desktop and its Start menu entry, found by the exe they open), and the uninstaller itself, which deletes itself a moment after it closes, along with the install folder. Shared group folders and shared worlds are never touched: they belong to the whole group. To remove a shared world, delete its folder by hand (check first that nobody in the group still plays it).
- **Also clear this PC's settings** is a checkbox, off by default. Ticked, it also deletes `%APPDATA%\WorldTorch`: the identity (player ID and name), the groups, where each game saves, local backups and the log. Unticked, they're kept, so installing again picks up where you left off.
- **It won't run while WorldTorch is running.** It says so, with **Try again**. Started from the Uninstall button, it first waits up to 30 seconds for the app to close.
- **It won't run while anything on this PC isn't in good standing,** since uninstalling would strand a lock for everyone else: a world you still hold (a session that didn't finish, or a put-back that failed), a world you put in maintenance, a group whose folder is missing, or a world or claim file that can't be read. It lists what's holding it up and offers **Open WorldTorch**, where you put the world back, clear maintenance, or find or forget the group. It never releases a lock itself. Both checks run again when you click **Uninstall**.

## Updates

At startup the app asks GitHub Releases for the latest version. If it's newer:

1. **Held back while a friend plays on an older version.** Every claim records the app version that wrote it. If any world in any of the player's groups has another player's live session claim from an older version (or from a build before versions were recorded), the update is skipped this time and the activity log says who and where. A claim counts as live once its heartbeat changes while the app watches it (for up to 3 minutes, the stale time, on this PC's clock), or at once if its put-back failed. A stale claim, one that stays unchanged for the whole 3 minutes (a crash), is ignored, as are released, taken-over and maintenance claims. One busy group holds the update back for all the player's groups.
2. **Getting the build.** The app takes a finished copy from the `updates\` folder of any of the player's groups when its SHA-256 hash matches the one GitHub publishes. Otherwise it downloads the build to a temp file on this PC (named with the player's name), checks the hash, copies it into the first group's `updates\` under a temporary name and renames it into place. If a friend's finished copy appeared meanwhile, the local file is deleted and theirs used.
3. **Spreading it.** The build is copied the same way (temporary name, hash check, rename) into the `updates\` folder of every other group the player is in, so friends in those groups don't download it again. A group whose folder can't be written is noted in the activity log; its players download the build themselves. The newest two builds are kept in each `updates\`.
4. **Installing.** With no session running, the app installs the build over the installed copy and restarts. A build without a matching hash from GitHub is never installed.

By default steps 2 to 4 happen without asking. To be asked first, turn off **Install updates without asking** in App settings, or set `"silent_update": false` in `%APPDATA%\WorldTorch\config.json` (the app writes the setting there, as `true`, the next time it saves the config). The app then asks "Version X is available. Update now?" after step 1, before anything is downloaded. Yes carries on with steps 2 to 4 as usual. No keeps the player on their version until the app's next start, when they're asked again, and nothing is downloaded or copied into any group's folder (friends still get the build from GitHub or from another player). The question isn't asked while a world is busy, or when running from source; the update then waits for the next start. Only JSON `false` (or the text `"false"`, `"no"`, `"off"` or `"0"`) turns silent updates off; anything else, or no setting, leaves them on.

Updates come from the latest release of [noelGordon96/WorldTorch](https://github.com/noelGordon96/WorldTorch), set in `src\worldtorch\updater.py` (`GITHUB_REPOSITORY`). The app asks GitHub for `releases/latest`, which is the newest published release that isn't a draft or marked as a pre-release. With no release yet, the check fails quietly and the activity log says so. A release is only used if:

- **Its tag is the version**, with or without a leading `v`: numbers separated by dots, optionally followed by `dev`, `a`, `b` or `rc` and a number (for example `v0.2.0`, `0.2.0`, `v1.0.0rc1`). Another tag is refused. The version is compared with the app's own (`__version__` in `src\worldtorch\__init__.py`), and only a newer one is installed, so bump `__version__` in the build to match the tag.
- **It has an asset named exactly `WorldTorch.exe`**, the packaged exe.
- **GitHub publishes the asset's SHA-256 digest** (`sha256:` and 64 hex digits). GitHub computes this itself for files uploaded to a release; there's nothing to add by hand. A release without a digest is never installed, and the downloaded file must match it.
- **Its download link is `https://`**, which GitHub's always is.

## Conflict backups

A player whose session looked stopped (no heartbeat for 3 minutes) can be taken over while their game is in fact still saving or putting back. Before writing the world back, the launcher checks the claims once, then again right before the shared `save\` is touched. If another player holds the world by then, `save\` is left alone: the late player's copy is saved aside in the world folder's `conflicts\<time>-<player ID>\` (`files\` holds the world's files, `conflict.json` says whose they are, which save they started from and who took the world), their claim is released, and they're told where the copy is. Their files also stay in their game's save folder. Conflict backups are never pruned. The group decides whether to use one, which is a manual job: whoever has the world copies it into their game's save folder while they play, then the folder can be deleted by hand.

## Recovery commands

These don't appear in `--help`, and the window won't offer them. Tell the group they exist when you set it up.

### `release`: free the world while the game is still running

```
python -m worldtorch release "<shared folder>\MyWorld"
```

The launcher normally frees the world by itself when you leave the shared world for another one. If it doesn't (for example after a game update changes its log), run this while `play` is still running on the same PC. It puts the world back and frees it, and the game keeps running.

### `force-take-over`: override a failed put-back

```
python -m worldtorch force-take-over "<shared folder>\MyWorld" [--no-game]
```

When a player's put-back fails, the world stays blocked until they fix it and run `upload`, because their PC holds the newest world. Nobody else can take it over the normal way. Use this only when that player can't fix it: say their PC is broken, or they're away and the group wants to keep playing.

- **Anyone can run it.** There's no admin role and no waiting period.
- **It asks you to type the world's name** to confirm. Anything else changes nothing.
- **It keeps the stuck player's last copies** in the shared folder's `kept_backups\<time>-<player ID>\`: their latest snapshot from play (if they had one) and the save version their claim recorded. These are never pruned; delete them by hand once they're no longer needed.
- **It logs who did it** in `overrides\<player ID>.json` in the shared folder. `status` shows the latest overrides to everyone.
- It then runs a normal session: copy in, play, put back. `--no-game` holds the world without launching the game.

The stuck player's newest progress isn't lost, but it won't be in the shared world. It stays on their PC, and the launcher backs it up locally (in AppData) the next time they play and copy the world in. Merging it back in is a manual job.
