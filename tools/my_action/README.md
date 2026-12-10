# my-action shortcuts

This directory contains the Ubuntu GNOME shortcut tools installed by `clib`.
The setup targets the current user account, not system-wide `/etc/dconf`
defaults.

## Requirements

- Ubuntu 24.04 with GNOME.
- `bash`, `python3`, `gsettings`, and `gnome-terminal`.
- `xdg-open` and a default file manager for the home-folder shortcut.
- Optional: `btop` or `htop` for the monitor shortcut.
- Optional: a browser for the interactive keyboard viewer.

## Install

From the repo root:

```sh
cd /home/canswang/clib
make install-shortcuts
```

The installer copies these commands to `~/.local/bin`:

```text
/home/canswang/.local/bin/my-action
/home/canswang/.local/bin/my-shortcuts
```

It also configures GNOME for fixed 9 workspaces and installs the shortcut
bindings read from the installed `my-action` metadata block.

## Commands

```sh
my-action terminal
my-action home
my-action toggle-theme
my-action apragma-shell
my-action monitor
my-action shortcuts
my-action help
```

`my-action home` opens `/home/canswang` in the default file manager.
Set `MY_ACTION_HOME` to override the folder path.

`my-shortcuts` displays the shortcut map:

```sh
my-shortcuts --gui
my-shortcuts --plain
my-shortcuts --html-out /tmp/my-shortcuts.html
```

The `--gui` mode opens an interactive keyboard layout. Highlighted keys and
shortcut rows can be clicked to show the action and executed command.

## Key Bindings

```text
Super+Alt+Return      Open terminal
Super+Shift+E         Open home folder
Super+Alt+D           Toggle dark/light mode
Super+Alt+A           Open apragma working shell
Super+Alt+M           Open btop/htop monitor terminal
Super+Alt+K           Open the interactive shortcut viewer

Super+Alt+1..9        Jump to workspace 1..9
Super+Shift+Alt+1..9  Move current window to workspace 1..9
```

The workspace shortcuts use GNOME native keybindings. The custom command
shortcuts call scripts under `~/.local/bin`.

## Updating The Map

The installed file is the local source of truth:

```text
/home/canswang/.local/bin/my-action
```

Edit the `BEGIN_MY_ACTION_SHORTCUTS` metadata block in that file, then run:

```sh
cd /home/canswang/clib
make configure-shortcuts
```

`my-shortcuts` also reads the installed `my-action` file each time it runs, so
the viewer follows the live metadata block.

## Development

Check the scripts without installing:

```sh
bash -n tools/my_action/my-action
python3 -m py_compile tools/my_action/my-shortcuts tools/my_action/install_ubuntu_shortcuts.py
make dry-run-shortcuts
```

Render a test HTML viewer from the repo copy:

```sh
tools/my_action/my-shortcuts --action-file tools/my_action/my-action --html-out /tmp/my-shortcuts.html
```

## Uninstall

Remove the clib-managed custom shortcut commands and installed scripts:

```sh
cd /home/canswang/clib
make uninstall-shortcuts
```

Workspace keybindings are left as GNOME settings after uninstall. Change them
manually in GNOME Settings if you want to restore the previous workspace
behavior.
