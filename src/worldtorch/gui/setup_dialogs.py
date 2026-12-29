"""Setup in the window: the player's name, their groups, then worlds.

A group is a set of friends with its own shared folder (the shared root,
WorldTorch (<group name>)), shared with them once. A player can belong to
several groups: they set up a new one (NewGroupDialog) or add one a friend
shared with them (ask_shared_group). First run asks for one of the two
(ask_first_group).

Every world in a group's shared root shows in the launcher by itself, and
needs nothing set up on this PC beyond where its game saves, which is one
setting per game (ask_save_folder). A new world is created under a group's
shared root as <Game>/<World>, optionally starting from a world already on
this PC (import).

The user sets up a shared world, not a game: the game is picked from the
profiles, and the profile does the rest in the background.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel,
    QLineEdit, QMessageBox, QPushButton, QRadioButton, QVBoxLayout, QWidget, QWizard, QWizardPage,
)

from ..app_config import SharedGroup, game_save_folder, same_folder, set_game_save_folder
from ..identity import create_identity
from ..profiles import ProfileError, available_profiles, check_game_world_name, load_profile
from ..shared_root import (
    ROOT_MARKER_FILE_NAME, game_folder, group_folder_name, group_name_from_folder, is_shared_root,
    prepare_shared_root, read_group_name, safe_folder_name, world_folder,
)
from ..storage import get_provider
from ..storage.base import ProviderStatus
from ..world import WORLD_SETTINGS_FILE_NAME, create_world

DEFAULT_STORAGE_PROVIDER = "onedrive"


def ask_player_name(parent=None):
    """First run: ask for the player's name and create this install's
    identity. Returns the Identity, or None if the player cancelled."""
    while True:
        name, accepted = QInputDialog.getText(
            parent, "Welcome to WorldTorch",
            "Your player name, as your friends will see it\n(you can change it later):")
        if not accepted:
            return None
        try:
            return create_identity(name)
        except ValueError as error:
            QMessageBox.warning(parent, "Player name", str(error))


def default_shared_parent_folder():
    """Where the shared root goes by default: the OneDrive folder, if Windows says where it is."""
    for variable in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        value = os.environ.get(variable)
        if value and Path(value).is_dir():
            return Path(value)
    return Path.home()


def world_folder_name(world_name):
    """A folder name for a new shared world, from its name."""
    return safe_folder_name(world_name)


def _name_taken(name, groups):
    return any(group.display_name.casefold() == name.strip().casefold() for group in groups)


class NewGroupDialog(QDialog):
    """Set up a new group: its name, and where its shared folder goes. The
    folder is made there as WorldTorch (<group name>), with the name in its
    marker file."""

    def __init__(self, parent=None, existing_groups=()):
        super().__init__(parent)
        self.existing_groups = list(existing_groups)
        self.setWindowTitle("New group")
        self.chosen = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 18)
        heading = QLabel("Set up a new group")
        heading.setObjectName("dialogTitle")
        layout.addWidget(heading)
        note = QLabel(
            "A group is the friends you share worlds with. Its worlds live in one shared folder, named after the "
            "group; share that folder with them once, and every world in it shows in their launcher. Each group "
            "only sees its own worlds.\n\nPut it in OneDrive (or another folder your friends sync), so they can "
            "see it. The app itself stays on this PC, never in the shared folder.")
        note.setObjectName("mutedText")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.name_edit = QLineEdit()
        self.location_edit = QLineEdit(str(default_shared_parent_folder()))
        form = QFormLayout()
        form.addRow("Group name:", self.name_edit)
        form.addRow("Stored in:", _folder_row(self.location_edit, "Browse...", lambda: _browse_folder(
            self, self.location_edit, "Where to put the group's shared folder")))
        layout.addLayout(form)
        self.result_label = QLabel()
        self.result_label.setObjectName("mutedText")
        self.result_label.setWordWrap(True)
        layout.addWidget(self.result_label)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept_group)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        for edit in (self.name_edit, self.location_edit):
            edit.textChanged.connect(self._show_result)
        self._show_result()
        self.resize(600, self.sizeHint().height())

    def target_folder(self):
        """The group's shared folder, from the name and location so far (or None)."""
        location = self.location_edit.text().strip()
        try:
            name = group_folder_name(self.name_edit.text())
        except ValueError:
            return None
        return Path(location) / name if location else None

    def _show_result(self):
        folder = self.target_folder()
        self.result_label.setText(f"The group's shared folder: {folder}" if folder is not None else "")

    def _accept_group(self):
        name = self.name_edit.text().strip()
        folder = self.target_folder()
        if not name or folder is None:
            QMessageBox.warning(self, "New group", "Give the group a name.")
            return
        if _name_taken(name, self.existing_groups):
            QMessageBox.warning(self, "New group", f"You already have a group called \"{name}\". Pick another name.")
            return
        location = folder.parent
        if not location.is_absolute() or not location.is_dir():
            QMessageBox.warning(self, "New group", f"{location} doesn't exist. Pick where to put the group's folder.")
            return
        if is_shared_root(folder):
            QMessageBox.warning(self, "New group", f"{folder} is already a group's shared folder. To use it, add it "
                                "as a shared group instead.")
            return
        if folder.is_dir() and any(folder.iterdir()):
            answer = QMessageBox.question(
                self, "New group", f"{folder} already has other files in it. Use it as the group's shared folder "
                f"anyway? (It gets a {ROOT_MARKER_FILE_NAME} file.)")
            if answer != QMessageBox.StandardButton.Yes:
                return
        provider = get_provider(DEFAULT_STORAGE_PROVIDER)
        if provider.provider_status(location) is ProviderStatus.OUTSIDE_PROVIDER:
            answer = QMessageBox.question(
                self, "New group", f"{location} isn't inside a {provider.display_name} folder, so your friends "
                "won't see the group's worlds unless they sync it some other way. Use it anyway?")
            if answer != QMessageBox.StandardButton.Yes:
                return
        try:
            prepare_shared_root(folder, name)
        except OSError as error:
            QMessageBox.warning(self, "New group", f"Couldn't make {folder}: {error}")
            return
        self.chosen = SharedGroup(name, folder)
        self.accept()


def ask_new_group(parent=None, existing_groups=()):
    """Set up a new group and make its shared folder. Returns the
    SharedGroup, or None if the player cancelled."""
    dialog = NewGroupDialog(parent, existing_groups)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    return dialog.chosen


def shared_group_from_folder(folder, existing_groups=()):
    """The SharedGroup for a group folder a friend shared, named from its
    marker file (or its folder name, for roots made before groups). Raises
    ValueError, explained for the player, if it isn't a group's shared
    folder or is already one of the player's groups."""
    folder = Path(folder)
    if any(same_folder(group.path, folder) for group in existing_groups):
        raise ValueError(f"{folder} is already one of your groups.")
    if not is_shared_root(folder):
        raise ValueError(
            f"{folder} isn't a group's shared folder (it has no {ROOT_MARKER_FILE_NAME}). If a friend shared it "
            "with you, add it to your OneDrive first (Add shortcut to My files), let it sync, then pick the folder "
            "named WorldTorch (group name).")
    return SharedGroup(read_group_name(folder) or group_name_from_folder(folder), folder)


def ask_shared_group(parent=None, existing_groups=()):
    """Join a group a friend shared: pick its folder. If its name clashes
    with what one of the player's groups is called, ask what to call it on
    this PC (its nickname). Returns the SharedGroup, or None if the player
    cancelled."""
    start = str(default_shared_parent_folder())
    while True:
        chosen = QFileDialog.getExistingDirectory(
            parent, "Pick the group's shared folder (WorldTorch (group name))", start)
        if not chosen:
            return None
        try:
            group = shared_group_from_folder(Path(chosen), existing_groups)
        except ValueError as error:
            QMessageBox.warning(parent, "Add a shared group", str(error))
            start = chosen
            continue
        name = group.name
        while _name_taken(name, existing_groups):
            name, accepted = QInputDialog.getText(
                parent, "Add a shared group", f"You already have a group called \"{name}\". What should this one "
                "be called on this PC?", text=name)
            if not accepted:
                return None
            name = name.strip()
            if not name:
                name = group.name
        return SharedGroup(group.name, group.path, nickname=name if name != group.name else "")


def ask_first_group(parent=None):
    """First run: create a group, or add one a friend shared. Returns the
    SharedGroup, or None if the player cancelled."""
    while True:
        box = QMessageBox(parent)
        box.setWindowTitle("Your groups")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText("Create a group, or add one a friend shared with you?")
        box.setInformativeText(
            "A group is the friends you share worlds with. Each group has its own shared folder, WorldTorch "
            "(group name), and only sees its own worlds. You can belong to several groups; add more later from "
            "Settings > Groups.\n\nIf a friend already shared their group's folder with you, add it to your OneDrive "
            "first (Add shortcut to My files).")
        create_button = box.addButton("Create a group", QMessageBox.ButtonRole.AcceptRole)
        add_button = box.addButton("Add a shared group", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        clicked = box.clickedButton()
        if clicked is create_button:
            group = ask_new_group(parent)
        elif clicked is add_button:
            group = ask_shared_group(parent)
        else:
            return None
        if group is not None:
            return group


def ask_save_folder(parent, profile):
    """Ask where the game saves on this PC, suggesting the profile's usual
    folder, and remember it for every world of that game. Returns the
    folder, or None if the player cancelled."""
    suggested = profile.expanded_default_save_folder()
    while True:
        box = QMessageBox(parent)
        box.setWindowTitle("Save folder")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(f"Where does {profile.display_name} save on this PC?")
        box.setInformativeText(f"Usually here:\n{suggested}\n\nThe launcher copies the shared world into this "
                               "folder while you play, and takes it out again afterwards. It's used for every "
                               f"{profile.display_name} world.")
        use_button = box.addButton("Use this folder", QMessageBox.ButtonRole.AcceptRole)
        browse_button = box.addButton("Choose another...", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        clicked = box.clickedButton()
        if clicked is use_button:
            folder = suggested
        elif clicked is browse_button:
            chosen = QFileDialog.getExistingDirectory(parent, "The game's save folder", str(suggested))
            if not chosen:
                continue
            folder = Path(chosen)
        else:
            return None
        if folder.is_absolute() and folder.is_dir():
            set_game_save_folder(profile.profile_name, folder)
            return folder
        QMessageBox.warning(parent, "Save folder", f"{folder} doesn't exist. Start the game once so it creates "
                            "its save folder, or pick the right one.")


@dataclass
class AddWorldRequest:
    """What the Add world wizard collected for a new shared world.
    carry_out_add_world does it."""
    folder: Path              # the shared world folder
    save_folder: Path         # where the game saves on this PC (for every world of the game)
    world_name: str = ""      # shown to players
    game_profile: str = ""    # the profile's file name
    game_world_name: str = "" # the world's name in the game
    import_local_world: bool = False


def carry_out_add_world(request, identity, report, make_session=None):
    """Create the shared world, remember where its game saves on this PC,
    then import the local world if asked. Runs off the window's thread.
    Returns the World."""
    world = create_world(request.folder, request.world_name, request.game_profile, DEFAULT_STORAGE_PROVIDER,
                         game_world_name=request.game_world_name)
    report(f"Created the shared world \"{world.world_name}\" in {world.folder}.")
    set_game_save_folder(request.game_profile, request.save_folder)
    if request.import_local_world:
        if make_session is None:
            from ..session import PlaySession
            make_session = PlaySession
        profile = load_profile(world.game_profile)
        session = make_session(world, identity, get_provider(world.storage_provider), profile,
                               request.save_folder, report=report)
        report(f"Importing \"{world.game_world_name}\" from {request.save_folder} "
               "(claiming the world takes about 20 seconds)...")
        result = session.import_local_world()
        report(result.message)
    report("Your friends see it in their launcher once OneDrive has synced it, and can play it from there.")
    return world


def _profile_choices():
    choices = []
    for name in available_profiles():
        try:
            choices.append((name, load_profile(name)))
        except ProfileError:
            continue
    return choices


def _browse_folder(parent, line_edit, title):
    start = line_edit.text().strip() or str(Path.home())
    chosen = QFileDialog.getExistingDirectory(parent, title, start)
    if chosen:
        line_edit.setText(str(Path(chosen)))


def _folder_row(line_edit, button_text, on_browse):
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(line_edit, 1)
    button = QPushButton(button_text)
    button.clicked.connect(on_browse)
    layout.addWidget(button)
    return row


class CreatePage(QWizardPage):
    """A new shared world. With groups it goes in the picked group's shared
    root, as <root>/<Game>/<World>; without any (tests, older setups) in a
    folder the player picks. A lone shared_root counts as one group."""

    def __init__(self, shared_root=None, groups=None):
        super().__init__()
        self.groups = list(groups or [])
        if not self.groups and shared_root is not None:
            self.groups = [SharedGroup(group_name_from_folder(shared_root), Path(shared_root))]
        self.setTitle("Set up a new shared world")
        self.setSubTitle("Pick the group and the game; the launcher knows how the game saves.")
        self.group_combo = QComboBox()
        for group in self.groups:
            self.group_combo.addItem(group.display_name, str(group.path))
        self.group_combo.setEnabled(len(self.groups) > 1)
        self.profiles = _profile_choices()
        self.game_combo = QComboBox()
        for name, profile in self.profiles:
            self.game_combo.addItem(profile.display_name, name)
        self.save_folder_edit = QLineEdit()
        self.new_world_button = QRadioButton("A new world")
        self.local_world_button = QRadioButton("A world already on this PC:")
        self.new_world_button.setChecked(True)
        group = QButtonGroup(self)
        group.addButton(self.new_world_button)
        group.addButton(self.local_world_button)
        self.local_world_combo = QComboBox()
        self.world_name_edit = QLineEdit()
        self.world_name_edit.setPlaceholderText("The name everyone sees, and the world's name in the game")
        self.parent_folder_edit = QLineEdit(str(default_shared_parent_folder()))
        self.result_label = QLabel()
        self.result_label.setWordWrap(True)

        layout = QFormLayout(self)
        if self.groups:
            layout.addRow("Group:", self.group_combo)
        layout.addRow("Game:", self.game_combo)
        layout.addRow("Its save folder here:", _folder_row(self.save_folder_edit, "Browse...", lambda: _browse_folder(
            self, self.save_folder_edit, "The game's save folder")))
        start_from = QWidget()
        start_layout = QVBoxLayout(start_from)
        start_layout.setContentsMargins(0, 0, 0, 0)
        start_layout.addWidget(self.new_world_button)
        local_row = QWidget()
        local_layout = QHBoxLayout(local_row)
        local_layout.setContentsMargins(0, 0, 0, 0)
        local_layout.addWidget(self.local_world_button)
        local_layout.addWidget(self.local_world_combo, 1)
        start_layout.addWidget(local_row)
        layout.addRow("Start from:", start_from)
        layout.addRow("World name:", self.world_name_edit)
        if self.shared_root is None:
            layout.addRow("Shared folder:", _folder_row(self.parent_folder_edit, "Browse...", lambda: _browse_folder(
                self, self.parent_folder_edit, "Folder in OneDrive for the shared world")))
        else:
            self.parent_folder_edit.setReadOnly(True)  # the game's folder in the shared root
        layout.addRow("", self.result_label)

        self.group_combo.currentIndexChanged.connect(self._group_changed)
        self.game_combo.currentIndexChanged.connect(self._game_changed)
        self.save_folder_edit.textChanged.connect(self._find_local_worlds)
        self.local_world_button.toggled.connect(self._start_from_changed)
        self.local_world_combo.currentIndexChanged.connect(self._start_from_changed)
        for edit in (self.world_name_edit, self.parent_folder_edit):
            edit.textChanged.connect(self._show_result)
        self._game_changed()

    @property
    def profile(self):
        index = self.game_combo.currentIndex()
        return self.profiles[index][1] if 0 <= index < len(self.profiles) else None

    @property
    def group(self):
        """The picked group, or None without groups."""
        index = self.group_combo.currentIndex()
        return self.groups[index] if 0 <= index < len(self.groups) else None

    @property
    def shared_root(self):
        """The picked group's shared root, or None without groups."""
        group = self.group
        return group.path if group is not None else None

    def _game_changed(self):
        if self.profile is not None:
            known = game_save_folder(self.profile)
            self.save_folder_edit.setText(str(known or self.profile.expanded_default_save_folder()))
            self._show_game_folder()
        self._find_local_worlds()

    def _group_changed(self):
        self._show_game_folder()
        self._show_result()

    def _show_game_folder(self):
        if self.shared_root is not None and self.profile is not None:
            try:
                self.parent_folder_edit.setText(str(game_folder(self.shared_root, self.profile)))
            except ValueError:
                self.parent_folder_edit.setText("")

    def _find_local_worlds(self):
        self.local_world_combo.clear()
        profile = self.profile
        found = profile.find_local_worlds(Path(self.save_folder_edit.text().strip())) if profile else []
        self.local_world_combo.addItems(found)
        self.local_world_button.setEnabled(bool(found))
        self.local_world_combo.setEnabled(bool(found))
        if not found:
            self.new_world_button.setChecked(True)
        self._start_from_changed()

    def _start_from_changed(self):
        importing = self.local_world_button.isChecked() and self.local_world_combo.count() > 0
        if importing:
            self.world_name_edit.setText(self.local_world_combo.currentText())
        self.world_name_edit.setReadOnly(importing)
        self._show_result()

    def importing(self):
        return self.local_world_button.isChecked() and self.local_world_combo.count() > 0

    def target_folder(self):
        if self.shared_root is not None:
            if self.profile is None:
                return None
            try:
                return world_folder(self.shared_root, self.profile, self.world_name_edit.text())
            except ValueError:
                return None
        name = world_folder_name(self.world_name_edit.text())
        parent = self.parent_folder_edit.text().strip()
        if not name or not parent:
            return None
        return Path(parent) / name

    def _show_result(self):
        folder = self.target_folder()
        group_note = f" Only the group \"{self.group.display_name}\" sees it." if self.group is not None else ""
        if folder is None:
            self.result_label.setText("")
        elif self.importing():
            self.result_label.setText(f"The shared world goes in {folder}, starting from your world "
                                      f"\"{self.local_world_combo.currentText()}\".{group_note}")
        else:
            self.result_label.setText(f"The shared world goes in {folder}. The first player to play creates the "
                                      f"world in the game, with exactly this name.{group_note}")
        self.completeChanged.emit()

    def isComplete(self):
        return self.profile is not None and self.target_folder() is not None

    def validatePage(self):
        name = self.world_name_edit.text().strip()
        try:
            check_game_world_name(name)
        except ValueError:
            QMessageBox.warning(self, "World name", f"\"{name}\" can't be used as a world's name. Leave out "
                                "\\ / : * ? \" < > | and don't start or end it with a dot or space.")
            return False
        save_folder = Path(self.save_folder_edit.text().strip())
        if not save_folder.is_absolute() or not save_folder.is_dir():
            QMessageBox.warning(self, "Save folder", f"{save_folder} doesn't exist. Start the game once so it "
                                "creates its save folder, or pick the right one.")
            return False
        folder = self.target_folder()
        if (folder / WORLD_SETTINGS_FILE_NAME).exists():
            QMessageBox.warning(self, "Shared folder", f"{folder} is already a shared world. Pick it in the list "
                                "to play it.")
            return False
        if self.shared_root is not None:
            if not self.shared_root.is_dir():
                QMessageBox.warning(self, "Shared folder", f"The group's shared folder isn't at {self.shared_root} "
                                    "any more. Restart the launcher to find it again.")
                return False
            return True  # the game's folder is made with the world; the root was checked when it was chosen
        parent = Path(self.parent_folder_edit.text().strip())
        if not parent.is_dir():
            QMessageBox.warning(self, "Shared folder", f"{parent} doesn't exist.")
            return False
        provider = get_provider(DEFAULT_STORAGE_PROVIDER)
        if provider.provider_status(parent) is ProviderStatus.OUTSIDE_PROVIDER:
            answer = QMessageBox.question(
                self, "Shared folder",
                f"{parent} isn't inside a {provider.display_name} folder, so your friends won't see the world "
                "and nobody can take it. Use it anyway?")
            if answer != QMessageBox.StandardButton.Yes:
                return False
        return True

    def nextId(self):
        return -1


class AddWorldWizard(QWizard):
    """A new shared world. (Worlds friends made show in the list by
    themselves.)"""

    CREATE_PAGE = 0

    def __init__(self, parent=None, shared_root=None, groups=None):
        super().__init__(parent)
        self.setWindowTitle("Add a shared world")
        self.setWizardStyle(QWizard.WizardStyle.ModernStyle)
        self.create_page = CreatePage(shared_root, groups)
        self.setPage(self.CREATE_PAGE, self.create_page)
        self.setStartId(self.CREATE_PAGE)
        self.resize(640, 460)

    def request(self):
        """The AddWorldRequest, once the wizard was accepted."""
        page = self.create_page
        name = page.world_name_edit.text().strip()
        return AddWorldRequest(
            page.target_folder(), Path(page.save_folder_edit.text().strip()),
            world_name=name, game_profile=page.game_combo.currentData(), game_world_name=name,
            import_local_world=page.importing(),
        )
