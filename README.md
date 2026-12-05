[![Pypi](https://img.shields.io/pypi/v/jellex.svg)](https://pypi.org/project/jellex/)

![jellex](https://github.com/kellyjonbrazil/jellex/raw/master/_images/jellex.png)

# Jello Explorer
TUI to filter JSON and JSON Lines data with Python syntax

Here is a video of `jellex` in action: https://youtu.be/-oR0yZ7JaO8

Jello Explorer (`jellex`) is a Text User Interface program to interactively process JSON and JSON Lines at the console using Python syntax. `jellex` uses [`jello`](https://github.com/kellyjonbrazil/jello) on the back-end to run the queries.

## Install
Jello Explorer can be installed via `pip`:

[![Pypi](https://img.shields.io/pypi/v/jellex.svg)](https://pypi.org/project/jellex/)
```bash
pip install jellex
```

## Usage
```
jellex [FILE]
```

Examples:
```
$ jellex file.json
```

or with data from STDIN:
```
$ git log | jc --git-log | jellex
```

or with process substitution:
```
$ jellex <(git log | jc --git-log)
```

Without a file or piped data, `jellex` starts with no data (`_` is an empty dict, like `jello -e`), so you can try out queries that build their own data.

An Editor window displays on the left and a Viewer window displays on the right. A Schema view can be toggled on the right and a Status window displays on the bottom.

The Editor window uses standard EMACS key bindings and allows you to type your Python syntax query. `_` is the loaded JSON from the file presented as a python dict or list of dicts. You can use dot notation or traditional python bracket notation to access key names.

As you modify your query, the Viewer and Schema windows will update with the latest results. If there are any errors in the query (syntax errors, etc.), they will be displayed in the Status window at the bottom.

Tab completions are available for current context list indicies and key names.

Use `CTRL-\` to toggle the focus between the Editor, Viewer, and Schema windows.

Scroll the Viewer left and right with `SHIFT-LEFT` and `SHIFT-RIGHT` (the Schema window when it has focus), also while typing in the Editor. The Editor, Viewer, and Schema windows also scroll left and right with `SHIFT` and the mouse wheel, or by swiping sideways on a trackpad, if the terminal sends these: macOS Terminal.app does not send the direction of a sideways swipe.

The Viewer and Schema windows are read-only. You can scroll them, and select text with `CTRL-SPACE` (or by dragging the mouse) and copy it with `ALT-W`, then paste it in the Editor with `CTRL-Y`.

Use `CTRL-S` to toggle the Schema window.

Use `CTRL-Q` or `CTRL-C`to exit.

Press `F1` or `CTRL-O` to show a Help window with all keyboard shortcuts. (On a Mac keyboard, `F1` may need the `fn` key.)

> Note: Reserved key names that cannot be accessed using dot notation can be accessed via standard python dictionary notation. (e.g. `_.foo["get"]` instead of `_.foo.get`)

Here is an example after running `jellex twitterdata.json` and modifying the query:

![jellex](https://github.com/kellyjonbrazil/jellex/raw/master/_images/jellex-twitterdata.png)

When you exit (`CTRL-Q` or `CTRL-C`), you will be presented with your `jello` filter:
```
$ jellex twitterdata.json
Your query:

jello '_[0].user'

$
```
