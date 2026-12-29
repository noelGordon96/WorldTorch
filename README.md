# WorldTorch

**Goal:** Smooth multiplayer on free file sharing, no paid servers.

> **Status: early development.** This is a from-scratch rewrite. Nothing is ready to install yet.

Share one game world with a small group of friends through a cloud folder you already use, such as OneDrive, instead of paying for a dedicated server.

## What it is

Have you ever thought about putting a game world in a shared Dropbox or OneDrive folder? Whoever wants to play copies it into their game's save folder, plays, then copies it back for the next person.

WorldTorch does that for you, with safeguards. When you launch a game through it, it checks whether someone else already has the world. If they do, it tells you who, so you can ask them to let you join their hosted session. If nobody does, it claims the world for you, copies the latest save in, launches the game, and puts the world back when you're done.

It's a "who's hosting" sign, not a server. It's built for close friends and small groups, roughly up to 5–10 players.

## How it works

- **Claims, not a shared lock file.** Each player writes their own claim file in the shared folder. Nobody edits a file someone else is editing, so the cloud service never has to merge two versions of one file.
- **Sync check before claiming.** Before claiming the world, it confirms your computer is online and your cloud folder is fully synced. It then waits and checks again that nobody else claimed the world in the meantime.
- **Always the latest save.** Each time the world is put back, its version number, the time, who put it back and file checksums go into the player's claim. The next player's launcher waits until the world files on their PC match, so it never loads a save that's still downloading or one version behind.
- **Copies only settled files.** It watches the game's process, not its window. Once the game has fully exited and its save files have stopped changing (and, where the game marks a finished save, look finished), it copies them back. A world can be a set of files or a whole folder; a folder is copied as a mirror, so old and new saves never mix.
- **In the game only while you have it.** Once the world is put back, the launcher moves it out of the game's save folder into a backup on your PC. So the game only lists the shared world while you have it checked out, nobody plays a stale copy by mistake, and every session copies the world in fresh. Importing a world moves it out the same way.
- **Local worlds only.** Some games (Valheim) can keep a world in Steam Cloud instead of the save folder, where it can't be shared. Before the game starts, the launcher checks for a cloud world of the same name, stops you if that's the only copy, and reminds you to pick the local world.
- **Releases the world when you leave it.** If you leave the shared world for another one without closing the game, the launcher sees it in the game's log, puts the shared world back and frees it for the others. Just logging out to the game's main menu keeps the world yours, so a short break (say, to change world settings) doesn't free it. The others are told how long ago you left.
- **A failed put-back is never silent.** If the world can't be put back, your claim says so straight away, so the others are told the newest world is still on your PC instead of seeing what looks like a crash. Closing the game before a brand-new world was ever created isn't a failure: there's nothing to put back, so the world is simply released.
- **Heartbeat while you play.** About once a minute it refreshes your claim and looks for new claims or conflicting copies of the world.
- **Crash recovery.** If a session ends without a clean exit (a crash, Alt+F4, or a power cut), the next player is told whose session never closed and offered that player's last snapshot. The player whose session crashed can also resume it, or put their world back without playing.
- **Conflict alerts.** If the cloud service creates a conflicting copy of a world, it says so loudly and won't upload anyone's world until the group picks which copy to keep.
- **Maintenance mode.** Any player can put the world in maintenance with a short note (for example, "Testing a mod, back tonight") so others know not to start a session. It can only be set while nobody has the world (the window doesn't offer it then), so whoever sets it is the only one acting on the world.
- **Log files to send in.** Everything in the window's activity log is also kept in a log file, `worldtorch.log` in the app's AppData folder, so a player who hits a problem can send it in. Each world keeps `world.log` in its folder: what happened to it (taken, copied in, game started and closed, put back, released, failures, maintenance set and cleared), player by player. Only the player holding the world writes it, so two PCs never edit it at once; a takeover is written by the player taking over, and whoever sets maintenance counts as holding it. Lines about a world are tagged with its name in the app log, and each player also keeps a copy of their lines for a group's worlds in that group's folder (`player_logs\<player ID>.log`), so the others can see what they did when they're not around. A log over about 1 MB is moved aside to `.old.log` and a new one started.
- **Backups.** The shared folder keeps the last 5 versions of the world, and a snapshot is taken during play whenever the save changes. Your PC also keeps its last 5 copies of the world: each one moved out of the game's save folder after a put-back, or found there before copying the world in.

## Which games work

The approach suits games where:

- World save files are fairly small.
- Character data is stored separately from world data.
- Players can easily join a world someone else is hosting.

Each game is described by a plain data file in [`profiles/`](profiles/): where it saves, which files make up a world, and how to launch it. New games can be added by pull request.

Tested so far, from the earlier version of this tool:

- **Valheim**: works beautifully.
- **ARK: Survival Evolved**: technically works, with two catches. World saves can grow large and need trimming (the game keeps its own backups inside the save). The world also stays tied to the character of the player who created it, so anyone else who loads it plays as that character.

If you try another game, please share what worked and what didn't.

## Supported cloud services

- **OneDrive**: first, in progress.
- **Dropbox**: planned next.
- Others later. Only the sync check differs between services.

## Requirements

- Windows 10 or 11.
- A cloud storage service that keeps a synced copy of its files on your computer. Every player needs access to the same shared folder.

macOS and Linux aren't supported.

## Development

Requires Python 3.12 or later. The app's code is the `worldtorch` package in `src/`. Install it once from the repo folder in editable mode, which also installs the packages it needs, so code changes take effect without reinstalling:

```
python -m pip install -e .
```

Start the window from source with:

```
python -m worldtorch.gui [--world-id <world ID> | --world "<shared folder>\MyWorld"]
```

- On first run it asks for your player name, then whether to create a group or add one a friend shared with you. A group is the friends you share worlds with; each has its own shared folder, `WorldTorch (<group name>)` (for example `WorldTorch (Weekend Crew)`), holding a folder per game and a folder per world under it, shared with those friends once. You can belong to several groups, and each group only sees its own worlds. **Settings** in the window holds **App settings** and **Groups**. Groups lists each of your groups, then **Create new group** (a name, and where its folder goes: OneDrive or wherever) and **Join a group** (one a friend shared). Clicking a group opens its settings: its name (renamed for everyone: the name goes into the group's shared folder and the folder is renamed to match, after a warning that every other member has to reconnect theirs), a local nickname (what it's called on your PC only), your player name in that group (what the others see in its worlds; empty means your default name), and its folder (change it, open it, or forget the group on this PC: its shared folder and worlds aren't touched; join it again any time). App settings has your default player name, whether updates install without asking, the game launch timeout (2 minutes by default), buttons that open the install folder, the settings folder and the log file, the version, and **Uninstall**, which closes the app and opens the uninstaller (`Uninstall WorldTorch.exe`, next to the installed exe, which can also be run on its own). The uninstaller removes WorldTorch from that PC only: the app, its installed version and its shortcuts, and this PC's settings only if you tick that box. Shared group folders and shared worlds are never touched; delete a shared world's folder by hand if you want it gone. It won't run while WorldTorch is running, or while you still hold a world, a put-back failed, you have a world in maintenance, or a group or world can't be checked: it lists what's holding it up and offers to open WorldTorch to sort it out (see [docs/setup.md](docs/setup.md)). If a group's folder is missing at startup, the app asks whether to find it, remove the group from this PC, or leave it for now; it never drops a group by itself. Finding it keeps the group's name, unless that name was only taken from the old folder's name. If your groups have no worlds yet, it offers to set one up (pick the group, the game and a name, and optionally start from a world already on this PC). Worlds friends made show up by themselves, ready to play. Every world of a game saves to the same folder on your PC, so the app keeps one save folder per game: the game's usual folder if it's there, otherwise the first **Play** asks once for that game.
- The app installs on each PC, not in a shared folder, with a small config in AppData holding your identity, your groups (each one's name, folder, nickname and your name in it) and where each game saves on your PC. Running the downloaded exe again only reinstalls it if it's newer than the installed copy; otherwise it just starts the installed one. At startup it checks GitHub for a new version; the first player to fetch one copies a hash-checked copy into every group's shared folder they're in, so it spreads from group to group, and it installs itself and restarts. That's silent by default; turn off "Install updates without asking" in App settings (or set `silent_update` to `false` in the config) to be asked before anything is downloaded. Every claim records the app version that wrote it, and the update waits while a friend in any of your groups is playing on an older version (see [docs/setup.md](docs/setup.md)).
- Each shared world is a card showing who has it, with its group's name at the bottom, since two groups can have worlds with the same name. Worlds from all your groups are listed together. The pictures come from your own PC, so no game artwork ships with the launcher: the card and banner show the game's art and logo from Steam's library cache (what Steam shows in your library), and the game's icon is read from its exe (found through Steam). Without Steam's art, the app draws a banner of its own. **+ Add world** is at the top, and clicking your player name opens App settings, where your default name is. Pick a card, then **Play**: the launcher takes the world, copies it in and starts the game, with a progress bar in the window while it does and a reminder of what to pick in the game (for Valheim: the world, and Start server with a password so friends can join). The window stays up until the game is running, then hides to the system tray. If the game isn't running within the game launch timeout (2 minutes unless changed in App settings; Steam hangs, the launch fails), the window comes back and offers to put the world back, so it isn't left held with nothing running. When the game closes, the window comes back and shows the world being put back and released, then shows a yellow **Syncing** while OneDrive uploads it, then **Ready** once it's synced. A popup only follows if the put-back failed; otherwise the result is in the activity log. If the game loads a different world mid-session, the shared world is put back and released silently, with no popup, flash or tray message to take focus from the game; the launcher keeps watching the game, and when it closes the window comes back as usual, with the card saying why (for example "Put back early: Valheim loaded a different world."). Cards show when the world was last put back and by whom (for example "Saved today at 21:40 by Noel") rather than a save number. The cards show each step of your own session (**Starting**, **Playing**, **Putting back**, **Syncing**), and a world a friend has shows **In use by** and their name. Closing the window with no game running exits the app; during a session it only hides (minimized if there's no tray), and the session still puts the world back and releases it. The tray icon is there whenever the app is running; open the window to see what's going on. The window, its taskbar button and the tray all use the app's icon, `assets\WorldTorch.ico`.
- When someone else has the world, **Join host** starts the game without taking it, with a reminder of how to join them. When their session has stopped (no heartbeat for 3 minutes), **Take over** is offered instead, optionally from their last snapshot. Your own unclosed session offers **Resume** and **Put back**. If someone took over your session before your world went back, the launcher checks again right before writing and saves your copy aside as a conflict backup in the world's `conflicts/` folder instead of overwriting theirs.
- **Desktop shortcut** makes a shortcut (with the game's icon, when its exe was found) that opens the launcher with `--world-id` for that world, skipping the list and playing it if it's free. It finds the world by its ID, so it keeps working after the world's folder or its group's folder is renamed or moved; shortcuts made before that used `--world` with the folder, which still works while the folder stays put.
- If the same world turns up in more than one folder (a copied folder, say, in the same group or another one), it's listed once, as a problem listing every copy, and can't be played until only one copy is left: playing one copy wouldn't stop someone else playing another.
- The recovery commands in [docs/setup.md](docs/setup.md) are never offered in the window.

The command-line tool runs the same core:

```
python -m worldtorch identity create "Your Name"
python -m worldtorch world create "<shared folder>\MyWorld" --name "My World" --game valheim [--game-world-name NAME] [--import [--save-folder PATH]]
python -m worldtorch world import "<shared folder>\MyWorld"
python -m worldtorch game save-folder valheim [--use-default | --set PATH]
python -m worldtorch status "<shared folder>\MyWorld" [--watch SECONDS]
python -m worldtorch play "<shared folder>\MyWorld" [--resume] [--take-over [--restore-snapshot]] [--no-game]
python -m worldtorch upload "<shared folder>\MyWorld"
python -m worldtorch maintenance on "<shared folder>\MyWorld" --note "Testing mods, back tonight"
python -m worldtorch maintenance off "<shared folder>\MyWorld"
```

- `world create`: `--game-world-name` is the world's name inside the game, which names its save folder or files (for Valheim, the folder `worlds_local\<name>`). It defaults to `--name`. `--import` starts the shared world from the one you already have on this PC: it sets the game's save folder on this PC (the one already known, the profile's usual one, or `--save-folder`) and puts your world in as its first save, then moves it out of the game's save folder (into a local backup).
- `world import`: the same import, for a shared world created earlier that has no save yet.
- `game save-folder`: shows or sets where the game saves on this PC, used for every world of that game. Without a setting, the profile's usual folder is used if it exists. `--use-default` accepts the usual folder, and `--set PATH` gives another.
- `play`: checks the world is a local one, takes the world and copies in the latest save. It then launches the game (through Steam if the profile has a Steam app ID) and puts the world back once the game exits, or as soon as the game's log shows a different world loading. After a put-back the world is moved out of the game's save folder; if a put-back fails, it stays there. With `--no-game` it holds the world until you press Ctrl+C instead. `--resume` continues your own unclosed session and keeps your PC's files. `--take-over` takes over a session that stopped (watched for 3 minutes first); add `--restore-snapshot` to continue from that session's last snapshot. `--take-over` never takes over a session whose put-back failed: its player runs `upload` once the problem is fixed.
- `upload`: puts the world back from your own unclosed session without playing, for example after the launcher crashed or a put-back failed.
- `release` (not listed in `--help`): a backup for the log watch. While `play` is running on this PC, it asks that session to put the world back and release it now, with the game still running.

Setting up a group, and the recovery commands left out of `--help`, are covered in [docs/setup.md](docs/setup.md). What the app supports, and what it doesn't do, is listed in [docs/supported-and-limitations.md](docs/supported-and-limitations.md). The questions to answer for each new game's profile are in [docs/profile-checklist.md](docs/profile-checklist.md).

The command-line tool takes world folders directly and doesn't use your groups. Each world folder (`<shared root>\<Game>\<World>`) holds `world.json`, `claims/`, `save/` (the world as last put back), `backups/` (one folder per earlier version), `snapshots/` (one folder per player), `world.log` (what happened to the world, player by player); see [docs/setup.md](docs/setup.md) for the rest. To act as a second player on one PC, set `WORLDTORCH_HOME` to another folder first (it holds that player's config; the older name `OFFLINE_GAME_SERVER_HOME` still works).

## Repository layout

- [`src/worldtorch/`](src/worldtorch/): the app itself (`gui/` holds the window).
- [`pyproject.toml`](pyproject.toml): the package's name, version source and dependencies.
- [`tests/`](tests/): the unit tests, kept apart from the app code.
- [`profiles/`](profiles/): one data file per supported game.
- [`assets/`](assets/): the app's own icon, `WorldTorch.ico` (every size from 16 to 256).
- [`WorldTorch.spec`](WorldTorch.spec): the PyInstaller build of the packaged exe.
- [`docs/`](docs/): group setup, what's supported and its limits, the checklist for a new game's profile, plus test findings in `docs/research/`.
- [`spikes/`](spikes/): throwaway experiments, not part of the app.

Run the tests from the repository root (after the editable install above) with:

```
python -m unittest discover tests
```

Build the packaged exe, `WorldTorch.exe`, from the repository root with PyInstaller (install it with `python -m pip install pyinstaller`, ideally in a virtual environment with `requirements.txt`):

```
python -m PyInstaller --noconfirm --clean WorldTorch.spec
```

It's one windowed exe in `dist\` (PyInstaller's working files go in `build\`; both are left out of Git), with the game profiles and the app icon bundled and the icon as the exe's own. Its version is `__version__` in `src\worldtorch\__init__.py`; for a release, match it to the tag (see [docs/setup.md](docs/setup.md)).
