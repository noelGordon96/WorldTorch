# Game profile checklist

The questions to answer for every new game before its profile is trusted. Each answer either goes into the game's profile (a plain data file in [`profiles/`](../profiles/), format in [`src/worldtorch/profiles.py`](../src/worldtorch/profiles.py)), or, if the app can't control or read it, becomes a known limit in [Supported and limitations](supported-and-limitations.md) and the game's research file.

Most of these questions came out of getting Valheim working; its answers are given under each question as a worked example. Valheim's details are in [`docs/research/valheim-save-format.md`](research/valheim-save-format.md).

## How to use it

1. Make a research file for the game, `docs/research/<game>-save-format.md`, and answer every question there: what you found, how you found it and on what date, and the game version.
2. Test with a throwaway world. Never commit a real world, save file or log: they can hold Steam account IDs, player names and network details.
3. Put what the app can use into `profiles/<game>.toml`, with a short comment on each value saying where it came from.
4. Anything marked **Gap** that you can't solve: add it to [Supported and limitations](supported-and-limitations.md) (what happens, what the player does about it) and say in the profile's comments that it's a known limit.
5. Run the [test pass](#13-test-pass) at the end. A profile isn't trusted until it has passed.

Each question says what's at stake, where the answer goes, and what's a gap.

---

## 1. The game itself

- [ ] **Name, as players know it.** Goes in `name`. Shown on cards and in messages.
- [ ] **Profile name** (the file name, lowercase, no spaces). Goes in the file name, `profiles/<name>.toml`, and in each world's `world.json`, so it can't change later.
- [ ] **Version tested.** Write it in the research file with the date. Save formats change with updates (Valheim's 1.0 update turned a world from two files into a folder).
- [ ] **Stores it's sold on** (Steam, Xbox app / Game Pass, Epic, GOG, the developer's own launcher). Each store can keep saves somewhere else and launch differently. Answer the rest of this checklist for each store you want to support; a store you don't check is a known limit.
- [ ] **Steam app ID**, if it's on Steam. Goes in `steam_app_id`. It's how the app launches the game, finds its exe for the icon, finds its art in Steam's library cache and finds Steam cloud worlds. Find it in the store page URL or in `steamapps\appmanifest_<ID>.acf`. **Gap without it:** no launching, no art, no icon (already listed in Supported and limitations).
- [ ] **Single player and multiplayer in one game, or a separate dedicated server program?** The app shares a world that a player hosts from their own game. A dedicated-server-only game doesn't fit as is.

*Valheim:* Steam app ID 892970, tested on 1.0 (December 2026), Steam only. Worlds are hosted from the game itself (Start server); a dedicated server exists but isn't needed.

## 2. Where saves live

- [ ] **The usual save folder on a player's PC.** Goes in `default_folder`, written with environment variables (`%USERPROFILE%`, `%APPDATA%`, `%LOCALAPPDATA%`), never a real user's path. The app uses it on a player's PC if it exists there; otherwise the player is asked once where the game saves, for every world of that game.
- [ ] **Is it the same for every player?** Look for parts that differ: a Steam account ID or a game-account ID in the path (`<Steam>\userdata\<account ID>\...`), a numbered profile slot, a language folder. **Gap if it differs:** the player has to pick the folder by hand at setup; say so in the profile comments and the setup reminder.
- [ ] **Is it inside Documents?** Windows often moves Documents into OneDrive. Then the game's own save folder is synced too, and OneDrive can make conflicted copies of a world that's also being shared. Note it, and test with Documents in OneDrive.
- [ ] **Is it inside the game's install folder?** Saves there can be wiped by a reinstall or a Steam "verify files", and may need admin rights. Note it as a risk.
- [ ] **Does each store keep it somewhere else?** The Xbox app in particular keeps saves in a container folder with generated names that can't be copied as plain files. **Gap** for any store whose saves aren't plain files.
- [ ] **What else sits beside the worlds?** Characters, settings, the game's own backups. Only the world is shared; the rest stays on each PC.

*Valheim:* `%USERPROFILE%\AppData\LocalLow\IronGate\Valheim\worlds_local`, the same for every player. Characters are separate, in `characters_local`, and aren't shared: each player brings their own.

## 3. What a world is on disk

- [ ] **A fixed set of files, or a folder?** A fixed set goes in `files` (for example `["{world}.fwl", "{world}.db"]`); a folder goes in `world_folder` (for example `"{world}"`). Use exactly one.
- [ ] **How are the names made from the world's name?** `{world}` stands for the world's name as the game writes it. Check names with spaces, capitals, brackets and characters Windows doesn't allow; check whether the game changes them (lowercase, underscores) and whether the display name can differ from the file name.
- [ ] **Do file names change from save to save?** Rotating names (save counters, revision numbers) mean the world must be treated as the whole folder and mirrored, so old and new files never mix. Valheim does this.
- [ ] **Files to leave out.** Caches the game rebuilds, PC-specific files, thumbnails, lock files. Goes in `ignore` (patterns, matched without case). Copying them wastes upload time and can carry one PC's settings to another.
- [ ] **The game's own backups and leftovers** beside the world (auto-backup folders, `.old` files, files from an older format). Make sure they don't match the world's names, so they're never copied or deleted.
- [ ] **How big is a world, and how many files?** A small world and a world after months of play. Size sets how long uploads and downloads take, which players feel at every start and finish. Note both.
- [ ] **How big do the saves get: the largest single file, and the whole world?** Note both for a new world and a long-played one, and how fast they grow. Some storage providers cap the size of a single file, Box's free plan for one, and others cap the total storage, which backups and snapshots multiply. **Gap** if a long-played world's largest file, or the world with its backups, can go over a supported provider's limit: say which provider and plan.
- [ ] **Does the world hold anything personal?** Account IDs, player names, chat. Real worlds then stay out of the repo, and the research file says so.
- [ ] **Does the world depend on anything outside it?** Mods, a seed file, a separate settings file, the host's character. Anything it needs that isn't copied is a gap.

*Valheim:* a folder, `worlds_local\<world>\`: `_main.<N>.fwl2`, `.db2`, `.chunks`, `.ok` and `<x>_<y>__<a>_<b>.chunk` map chunks. `<N>` and chunk revisions change every save, so the folder is mirrored. `cacheMinimap*` is ignored. `_backup_auto-...` sibling folders and `.fwl.old`/`.db.old` files are left alone. A small test world is about 0.9 MB in 8 files, the largest a map chunk of about 350 KB. A long-played world (TheNewWorld) is 41.3 MB in 69 files, the largest a map chunk of 2.6 MB; with the five backups the shared folder keeps, that's roughly 250 MB of the group's storage. The `.fwl2` holds the Steam account that made the world, so real worlds are personal data.

## 4. How to tell a save is finished

The app only copies a world once it's whole. Getting this wrong means copying a half-written world.

- [ ] **Is there a marker written last?** A file, or a known last step. Goes in `finished_save`: patterns that must each match exactly one file once a save is complete.
- [ ] **What does a save in progress look like?** Temporary files, two sets of files at once, a file that grows. Save during a test and list the folder mid-save if you can.
- [ ] **How long does a save take?** For a small and a large world. `settle_seconds` (how long the files must stay unchanged before copying) must be comfortably longer than the gaps between writes in one save.
- [ ] **In what order are the files written?** The log may say (Valheim's does). Confirms which file is last.
- [ ] **Does the game save on quit, on leaving the world, or only on autosave?** If quitting doesn't save, progress since the last autosave is lost when the app puts the world back. **Gap** if quitting doesn't save.
- [ ] **Does the game keep files open or locked while running?** If it holds the world's files open, copying in while it runs fails. The app refuses to start a session with the game running for this reason.

*Valheim:* a finished save leaves exactly one set of `_main` files, with `.ok` written last (the log's save order shows it; not yet confirmed from the files alone, so the app also waits for the files to stop changing). A save takes about 1.5 s for a small world; `settle_seconds = 10`. Valheim saves when leaving the world and when quitting from inside it.

## 5. Cloud saves

- [ ] **Does the game have cloud saves (Steam Cloud or its own)?** If a world can live only in the cloud, there's nothing in the save folder for the app to share.
- [ ] **Where does a cloud world sit on disk?** For Steam Cloud, usually `<Steam>\userdata\<account ID>\<app ID>\remote\...`. Goes in `steam_cloud_folder` (relative to `remote`), so the app can spot a world that's only in the cloud and stop before the session.
- [ ] **Can a player move a world between cloud and local in the game?** Then the reminder tells them how. **Gap** if they can't.
- [ ] **Does Steam Cloud also sync the local save folder?** If Steam syncs the same folder the app copies into, Steam and the app can fight over it. Test: put a world back, start the game on another PC, and check Steam didn't restore an older copy.
- [ ] **Does the log say when a world is a cloud world?** Useful for a clearer message.

*Valheim:* cloud worlds live in `<Steam>\userdata\<account ID>\892970\remote\worlds\<world>\`, same layout; `steam_cloud_folder = "worlds/{world}"`. Valheim's menu moves a world between cloud and local. The log writes `Cloud Save: ... /worlds/<name>/...` for a cloud world. The app stops a session when the cloud copy is the only one, and otherwise reminds the player to pick the local world.

## 6. Launching and watching the game

- [ ] **The game's process name**, as Task Manager shows it. Goes in `process_name`. The app watches it to know the game started and when it exits.
- [ ] **Launchers and helper processes.** Does a launcher start first and then the real game? Does an anti-cheat or crash reporter outlive the game? The app must watch the process that really holds the world. **Gap** if the game restarts itself under another name.
- [ ] **Launch through Steam** (`steam://rungameid/<ID>`) works? Does it show a launcher window or a "choose how to play" dialog first? Note what the player sees.
- [ ] **Can the game be told which world to open** (a command-line option or a config file)? Then a future version could skip the world list. Until then the reminder tells the player what to pick. Not a gap, but worth knowing.
- [ ] **How long does it take to start?** The window waits 2 minutes for the process by default, then offers to put the world back or keep waiting (the game launch timeout in App settings, `DEFAULT_GAME_START_TIMEOUT_MINUTES` in `app_config.py`); the command line waits 5 minutes (`game_start_timeout_seconds`). A slower first start (shader compiling, updates) needs noting.
- [ ] **What happens if the game updates itself on launch?** Steam may hold the launch while it updates. Test once.
- [ ] **Non-Steam stores:** how is the game started there? **Gap:** the app doesn't launch them; the player starts the game themselves (already listed).
- [ ] **Reminders.** What the host picks to load the shared world and let friends in (`play_reminders`), and what a friend does to join (`join_reminders`). `{world}` and `{host}` are filled in. Keep each to one short step.

*Valheim:* `process_name = "valheim.exe"`, launched through Steam with no launcher in between. The host picks their character, then the world, and ticks Start server with a password; friends use the Join game tab or the host's join code.

## 7. The game's log

The log is how the app knows what's happening inside the game while it runs.

- [ ] **Where is the log, and does it move on start?** Goes in `file`, and `previous_file` if the game renames the last log at start (so the app never reads an old session's lines).
- [ ] **Is it written as things happen, or in bursts?** A log flushed only on exit is no use during play. **Gap** if so.
- [ ] **A line for a world opening, naming the world?** Goes in `world_loaded`, a pattern with a `world` group. With it, the app can tell the shared world loaded, and that a *different* world loaded (the shared one is then put back and released while the game keeps running). **Gap without it:** the world is only released when the game closes, or with the hidden `release` command.
- [ ] **A line for the world closing** (back to the main menu)? Goes in `world_closed`. With it, players who log out to the menu keep the world, and the others are told how long ago they left. Check it on logging out, on quitting from inside the world, and on disconnecting from a friend's server.
- [ ] **A line for starting as a host or server?** Could later check the host remembered to start a server. Note it.
- [ ] **A line for a save starting and finishing?** Confirms the save order (section 4) and could later replace waiting for files to settle.
- [ ] **A line when a cloud world is saved?** (Section 5.)
- [ ] **Line format.** Timestamps, encoding, whether world names are quoted, how names with brackets or quotes appear. Write the pattern so odd names still match.
- [ ] **Personal data in the log.** Account IDs, IP addresses, join codes, lobby IDs. The app reads the log but never copies it; don't paste real lines with these into docs or tests.

*Valheim:* `Player.log`, moved to `Player-prev.log` at start, under `%USERPROFILE%\AppData\LocalLow\IronGate\Valheim\`; written as things happen. `ZNet.LoadWorld: <name> (<name>), save number <N>` for a world loading; `ZNet Shutdown` for the world closing (seen on logging out and on quitting from inside the world; disconnecting from a friend's server not yet checked). Server start logs `Registering lobby` and `New session server "<name>"`. Saves log `World save (1/5)` to `(5/5) done`. The log holds join codes and network IDs, so it's never copied.

## 8. Autosave and forcing a save

This decides how much progress a crash can lose, and whether the app can make sure the world is saved before it's put back or released.

- [ ] **Does the game autosave, and how often?** Write the interval and how you measured it (watch the save folder or the log during play).
- [ ] **Can the interval be changed?** Where: an in-game setting, a config file, a launch option, a server setting. Who can change it: only the host, or anyone. Could the app set it for the session?
- [ ] **Can a save be forced?** A menu item, a key, a console command, a server command. Does it need cheats or a console enabled? Could the app trigger it (a command-line option, a file the game watches), or only remind the player?
- [ ] **Does a save happen when the world is released mid-game** (loading another world, logging out)? If not, releasing the world while the game runs could put back stale files. **Gap** if not.
- [ ] **When friends play in the host's world, does their progress save into it?** In host-based games it usually does, at the host's saves. Note whether a friend leaving early triggers a save.
- [ ] **Snapshots.** The app copies the world during play whenever the files have changed and settled (at most once every 5 minutes), so a crash loses no more than since the last game save. With a long autosave interval, snapshots can't help more than that: note the worst case.

*Valheim:* saves when leaving the world and on quit, so put-back and mid-game release get a fresh save. **Still to check:** the autosave interval, whether it can be changed from the client (not just a dedicated server), and whether a save can be forced. Until checked, the worst case after a crash is whatever the game last saved.

## 9. Multiplayer

- [ ] **How do friends join?** Steam friends list, a join code, an IP address, a server browser. Goes in `join_reminders`.
- [ ] **Does the host need to do anything to let friends in?** (Valheim: tick Start server, set a password.) Goes in `play_reminders`.
- [ ] **Is crossplay or a game account involved?** Note anything a friend needs set up once.
- [ ] **What does a joining friend need on their PC?** The game, the same version, the same mods. Not the world: the host's game holds it.
- [ ] **Can the host leave while others play?** In most host-based games the world closes for everyone. The app's sign makes the host the one who has the world, so this is expected; note it.
- [ ] **Does a friend's own copy of the world matter?** If a friend also opens the world alone while someone hosts it, two copies split. The app's claims prevent that only when everyone launches through the app.

*Valheim:* the host ticks Start server and sets a password; friends join through the Join game tab or a join code. The world closes for everyone when the host leaves.

## 10. Game versions and mods

- [ ] **Does a world record the game version that last saved it?** Where (a header in a file, the log's load line)? An older game opening a newer world can fail or damage it.
- [ ] **What happens when an older version opens a newer world?** Test once if you can. **Gap:** the app doesn't check game versions between players yet; note what players should do (everyone updates before playing).
- [ ] **Do game updates change the save format?** Check patch notes for save changes; a format change means re-checking sections 3 and 4.
- [ ] **Mods.** Does the world depend on mods being installed? Where do they live? The app shares only the world, so every player needs the same mods. **Gap:** the app doesn't check mods.

*Valheim:* the `.fwl2` and `.ok` both hold a world version number (42 in 1.0). Mods aren't covered.

## 11. Personal data and the repo

- [ ] **Paths written generically** (`%USERPROFILE%`, `%APPDATA%`, `%LOCALAPPDATA%`), never a real user's.
- [ ] **No game artwork in the repo.** The icon is read from the game's exe on the player's PC, and pictures from Steam's library cache there; neither is copied.
- [ ] **No real saves, logs, account IDs, join codes or player names** in the profile, research file or tests. Test worlds and personal notes stay out of the repo.

## 12. Gaps become known limits

For each **Gap** above that applies to the game:

1. Say in the profile's comments what the app can't do for this game, and why.
2. Add an entry to [Supported and limitations](supported-and-limitations.md): what happens, and what the player does about it. If it's already there for another game, add the game's name to it.
3. If a gap could be closed later (a log line not found yet, an autosave setting not checked), say what would close it in the research file, so the next person knows where to look.

## 13. Test pass

With a throwaway world, on the PC that has the profile:

1. **Set up:** add the world in the window, and check the suggested save folder is right.
2. **Play and put back:** Play, make a visible change in the game (build something), quit normally. The world goes back with a new save version, and the game's save folder no longer lists it.
3. **Second player:** on another PC (or with `WORLDTORCH_HOME` set to another folder as a second player), Play the same world and check the change is there.
4. **Mid-save:** put back while the game is still saving, if you can catch it; the app waits instead of copying half a save.
5. **Log:** load the shared world (the activity log says so), log out to the menu (the world is kept, with the time), load it again, then load a different world (the shared one is put back and released).
6. **Cloud world:** if the game has cloud saves, try a cloud-only world and check the app stops before the session.
7. **Crash:** close the launcher with Close anyway mid-session, then open it again: Resume carries on. Do it again and let it sit: after 3 minutes a second player sees the session stopped and can take over from the last snapshot.
8. **Join host:** a friend uses Join host and gets in with the reminders alone.

Write the results, with the date and game version, in the game's research file.
