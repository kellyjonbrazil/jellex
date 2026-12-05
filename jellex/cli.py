"""jellex - query JSON at the command line with python syntax"""

import os
import sys
import argparse
import ast
import gc
import collections.abc
import json
import re
import textwrap
import threading
import time
from json.decoder import JSONDecodeError
import jellex
import jello
from jello.lib import opts, load_json, pyquery, Json, Schema

try:
    from jello.dotmap import DotMap
except ImportError:
    # jello 2.1.0+ replaced DotMap with a dict subclass, which needs no conversion
    class DotMap:
        pass

# The DotMap library of jello < 2.1.0 (not the jello 2.1.0 shim). jello 1.x
# prints a DotMap inside a new dict or list as {} (jello #75).
LEGACY_DOTMAP = DotMap if DotMap.__module__ == 'jello.dotmap' else None

from pygments.lexers import JsonLexer
from pygments.lexers.python import PythonLexer
from pygments.lexers.javascript import JavascriptLexer

from prompt_toolkit import Application
from prompt_toolkit.formatted_text import to_formatted_text, HTML
from prompt_toolkit.widgets import Frame, TextArea
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.document import Document
from prompt_toolkit.layout import ScrollablePane, Dimension, ConditionalContainer
from prompt_toolkit.layout.containers import VSplit, HSplit, Window, Float, FloatContainer
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
from prompt_toolkit.layout.margins import NumberedMargin
from prompt_toolkit.layout.layout import Layout
from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.key_binding.bindings.focus import focus_next
from prompt_toolkit.keys import Keys
from prompt_toolkit.lexers import PygmentsLexer
from prompt_toolkit.filters import Condition, has_focus
from prompt_toolkit.key_binding.bindings import mouse as mouse_bindings
from prompt_toolkit.mouse_events import MouseButton, MouseEventType, MouseModifier
from prompt_toolkit.utils import get_cwidth
from prompt_toolkit.input.defaults import create_input


class VersionAction(argparse.Action):
    """Print version information like `jello -v`. argparse's own 'version' action would rewrap the lines."""
    def __init__(self, option_strings, dest=argparse.SUPPRESS, default=argparse.SUPPRESS, help=None):
        super().__init__(option_strings, dest=dest, default=default, nargs=0, help=help)

    def __call__(self, parser, namespace, values, option_string=None):
        py_ver = '.'.join(str(n) for n in sys.version_info[:3])
        print(textwrap.dedent(f'''\
            jellex:  Version: {jellex.__version__}
                     jello Version: {getattr(jello, '__version__', 'unknown')}
                     Python Version: {py_ver}
                     Python Path: {sys.executable}
                     Author: {jellex.AUTHOR}
                     Website: {jellex.WEBSITE}
                     Copyright: {jellex.COPYRIGHT}
                     License: {jellex.LICENSE}
        '''))
        parser.exit()


parser = argparse.ArgumentParser(prog='jellex',
                                 description='Interactive JSON Explorer using Python syntax.')
parser.add_argument('-v', '--version', action=VersionAction,
                    help='version information')
parser.add_argument('filename', nargs='?',
                    help='JSON or JSON Lines file to open. Without it, jellex reads STDIN, '
                         'or starts with no data when STDIN is a terminal')
args = parser.parse_args()

opts.nulls = True

# read the data from STDIN only when there is no file and STDIN is not a terminal
data_from_stdin = not args.filename and sys.stdin is not None and not sys.stdin.isatty()

try:
    if args.filename:
        with open(args.filename) as file:
            input_text = file.read()
    elif data_from_stdin:
        input_text = sys.stdin.read()
    else:
        input_text = ''

except Exception as e:
    source = 'that file' if args.filename else 'STDIN'
    print(f'jellex: There was a problem reading {source}:\n        {e}', file=sys.stderr)
    sys.exit(1)

# with no data, `_` is an empty dict, like `jello -e`
empty_data = not input_text.strip()

if empty_data:
    jdata = {}
else:
    try:
        jdata = load_json(input_text)
    except JSONDecodeError:
        source = 'That was not a JSON or JSON Lines file' if args.filename else 'STDIN was not JSON or JSON Lines'
        print(f'jellex: {source}.', file=sys.stderr)
        sys.exit(1)

del input_text

# The loaded data never changes, so keep the garbage collector from scanning
# it: a full scan of a large file holds up the TUI (e.g. 0.35s for 35MB)
# while a query runs in the background.
gc.freeze()
schema_out = Schema()

# The Viewer and Schema windows show at most this many characters, and only
# the data needed for them is formatted, so queries on large data stay fast.
MAX_OUTPUT_CHARS = 10000


def trim_for_display(data, budget=MAX_OUTPUT_CHARS):
    """
    Return a copy of data with its lists and dicts cut short after about
    `budget` characters of output, and whether anything was cut.

    The JSON and schema output of the copy start with the same `budget`
    characters as the output of the whole data: each value counts no more
    characters than it prints, and nothing is cut until the count reaches
    `budget`. So the copy can be formatted instead of the data, which takes
    milliseconds instead of seconds for large results. Values other than
    lists and dicts (including the DotMaps of jello 1.x) are kept as they
    are, so each jello version formats (or rejects) them as usual.
    """
    remaining = budget
    trimmed = False

    def cost(value):
        if isinstance(value, str):
            return len(value)
        if isinstance(value, (int, float)):
            return len(repr(value))
        return 1

    def walk(value):
        nonlocal remaining, trimmed
        if isinstance(value, dict) and not (LEGACY_DOTMAP and isinstance(value, LEGACY_DOTMAP)):
            copy = {}
            for key, item in value.items():
                if remaining <= 0:
                    trimmed = True
                    break
                remaining -= cost(key)
                copy[key] = walk(item)
            return copy

        if isinstance(value, list):
            copy = []
            for item in value:
                if remaining <= 0:
                    trimmed = True
                    break
                copy.append(walk(item))
            return copy

        remaining -= cost(value)
        return value

    return walk(data), trimmed


def cut_output(text):
    """Cut text to MAX_OUTPUT_CHARS at the end of a line. Returns the text and whether it was cut."""
    if len(text) <= MAX_OUTPUT_CHARS:
        return text, False

    text = text[:MAX_OUTPUT_CHARS]
    end = text.rfind('\n')
    return (text[:end] if end > 0 else text), True


def get_item_stats(item, output, truncated):
    """`output` is the Viewer text for item, and `truncated` says whether it was cut"""
    items = 0

    if isinstance(item, (bool, float, int, str)) or item is None:
        items = 1
    elif isinstance(item, (list, dict)):
        items = len(item)

    if isinstance(item, str):
        size = str(len(item))
    elif isinstance(item, (float, int)) and not isinstance(item, bool):
        size = str(len(str(item)))
    elif isinstance(item, (list, dict)):
        # the length of the JSON text, which is only known up to the cut
        size = f'{MAX_OUTPUT_CHARS}+ (output truncated)' if truncated else str(len(output))
    else:
        size = '0'

    return to_formatted_text(HTML(f'<green><b>items:</b></green> {items}\n<green><b>item size:</b></green> {size}'))


_NO_ITEM = object()


def take_generator_items(generator):
    """
    Pull items from a generator one at a time, only until the Viewer is
    full, so long-running or endless generators still show their first
    items. Returns the items taken, their JSON Lines output, and whether
    the generator had more items than were taken.
    """
    items = []
    lines = []
    total = 0
    more = False

    try:
        for item in generator:
            # jello 2.0.0+ already converts DotMaps back to dicts
            if isinstance(item, DotMap):
                item = item.toDict()

            # one compact JSON line per item, like `jello -l`
            line = json.dumps(item, separators=(',', ':'), ensure_ascii=False)
            items.append(item)
            lines.append(line)
            total += len(line) + 1

            if total >= MAX_OUTPUT_CHARS:
                # stop here: the remaining items are never computed
                more = next(generator, _NO_ITEM) is not _NO_ITEM
                break
    finally:
        if hasattr(generator, 'close'):
            generator.close()

    return items, '\n'.join(lines), more


def get_generator_stats(items, more):
    count = f'{len(items)}+' if more else f'{len(items)}'
    kind = 'generator (more items not shown)' if more else 'generator'
    return to_formatted_text(HTML(f'<green><b>items:</b></green> {count}\n<green><b>type:</b></green> {kind}'))


def run_query(query_text, with_schema):
    """
    Run a query and format its output for the windows. It changes no shared
    state (and uses its own jello Json and Schema objects), so it can run in a
    worker thread. Returns a dict for apply_result().
    """
    try:
        result = pyquery(jdata, query_text)

        if isinstance(result, collections.abc.Iterator):
            # show generator output as JSON Lines, like `jello -l`
            items, output, more = take_generator_items(result)
            # the schema of the items taken has the same _[0], _[1]... paths
            # that `jello -s` prints for a generator
            data = items
            done = {'response': items,
                    'is_generator': True,
                    'output': cut_output(output)[0],
                    'status': get_generator_stats(items, more)}

        else:
            data, trimmed = trim_for_display(result)
            output, cut = cut_output(Json().create_json(data))
            done = {'response': result,
                    'is_generator': False,
                    'output': output,
                    'status': get_item_stats(result, output, trimmed or cut)}

        done['display_data'] = data
        done['schema'] = None
        if with_schema:
            try:
                done['schema'] = cut_output(Schema().create_schema(data))[0]
            except Exception:
                pass

        return done

    except Exception as e:
        exception_name = e.__class__.__name__.replace('<', '').replace('>', '')
        exception_message = str(e).replace('<', '').replace('>', '')
        return {'error': to_formatted_text(HTML(f'<red><b>{exception_name}:</b></red>\n<red>{exception_message}</red>'))}


def apply_result(done):
    """
    Use the result of run_query(). After an error, only the Status window
    changes: the last good output stays.
    """
    global last_output
    global last_schema_output
    global status_text
    global response
    global response_is_generator
    global display_data
    global schema_is_current

    if 'error' in done:
        status_text = done['error']
        return

    response = done['response']
    response_is_generator = done['is_generator']
    display_data = done['display_data']
    last_output = done['output']
    status_text = done['status']

    if done['schema'] is not None:
        last_schema_output = done['schema']
        schema_is_current = True
    else:
        schema_is_current = False
        if show_schema:
            get_schema()


def get_json(query_text):
    """Run a query now and update the output, status, and the schema if it is shown"""
    apply_result(run_query(query_text, show_schema))


def get_schema():
    """Updates last_schema_output. Only runs while the Schema window is shown."""
    global last_schema_output
    global schema_is_current

    try:
        last_schema_output = cut_output(schema_out.create_schema(display_data))[0]
        schema_is_current = True
    except Exception:
        pass


# Initial content
query = Buffer()
query.text = '_'
last_output = ''
last_schema_output = ''
status_text = ''
response = None
response_is_generator = False
display_data = None
schema_is_current = False
show_schema = False
get_json(query.text)


MAX_INDEX_COMPLETIONS = 1000


# the part of a query being completed: `.name`, `.`, or `[...`
_TYPED_PART = re.compile(r'(\.[A-Za-z_]\w*|\.|\[[^\[\]]*)$')
# a simple path into the input data, like _.a[0]["b c"], at the end of the text
_TRAILING_PATH = re.compile(r'(?<![\w.\])])_(?:\s*\.\s*[A-Za-z_]\w*|\s*\[[^\[\]]*\])*$')
_PATH_PART = re.compile(r'''\s*(?:\.\s*([A-Za-z_]\w*)|\[\s*(-?\d+|"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')\s*\])''')


def resolve_path(path):
    """
    Find the value of a simple path like _.a[0]["b c"] in the input data,
    without running a query. Returns ('found', value), ('missing', None) if
    the path is not in the data, or ('complex', None) if the path has other
    parts, like _[i] or _[1:3].
    """
    value = jdata
    pos = 1
    while pos < len(path):
        part = _PATH_PART.match(path, pos)
        if not part:
            return 'complex', None
        name, index = part.groups()
        try:
            if name is not None:
                if not isinstance(value, dict):
                    return 'missing', None
                value = value[name]
            else:
                value = value[ast.literal_eval(index)]
        except (KeyError, IndexError, TypeError):
            return 'missing', None
        pos = part.end()

    return 'found', value


def completion_source(text, typed):
    """
    The value whose keys or indexes complete the query text: for
    `_.a[0].na`, the value of _.a[0] in the input data. (Not the last
    result: after `_.name` and then `_.n`, that is the name string.) For
    other queries, e.g. `x.n` in a comprehension, the last result.
    """
    if typed:
        path = _TRAILING_PATH.search(text[:typed.start()])
        if path:
            status, value = resolve_path(path.group())
            if status != 'complex':
                return value

    return response


def keys_of(value):
    # only string keys: the completer needs strings, and keys like 1 or None
    # (e.g. from `{1: 1}`) can't be used with dot notation
    if isinstance(value, (dict, DotMap)):
        return [key for key in value.keys() if isinstance(key, str)]
    return []


def indexes_of(value):
    # a longer list of completions is slow to match and to show
    if isinstance(value, list):
        return [f'[{i}]' for i in range(min(len(value), MAX_INDEX_COMPLETIONS))]
    return []


def completion_words(text):
    """
    The completions for the query text before the cursor, and the part of
    the text they replace. After a dot, the keys of the value before it,
    also for a dot with nothing after it yet (`_.`). After `[`, the indexes.
    """
    try:
        typed = _TYPED_PART.search(text)
        value = completion_source(text, typed)
        if typed and typed.group().startswith('.'):
            return keys_of(value), typed.group()[1:]
        if typed:
            return indexes_of(value), typed.group()
        word = re.search(r'\w*$', text).group()
        return keys_of(value) or indexes_of(value), word
    except Exception:
        # a completion problem should never crash the TUI
        return [], ''


def get_completions():
    """The completions for the query at the cursor"""
    return completion_words(query.document.text_before_cursor)[0]


class QueryCompleter(Completer):
    def get_completions(self, document, complete_event):
        words, typed = completion_words(document.text_before_cursor)
        for word in words:
            if word.startswith(typed):
                yield Completion(word, start_position=-len(typed))


def refresh_windows():
    viewer_window.text = last_output
    schema_window.text = last_schema_output
    status_window.content = FormattedTextControl(status_text)


# Queries run in a worker thread, so typing never waits for them. One query
# runs at a time: text typed meanwhile is run next, as one query. A thread
# can't be stopped, so a query that runs longer than this is abandoned (its
# result is ignored) when there is newer text to run.
ABANDON_QUERY_SECONDS = 2

app = None              # the Application, once it is created
query_runs = 0          # queries started; only the latest one's result is used
query_started = None    # time.monotonic() of the running query, or None
waiting_query = None    # query text still to run, or None
retry_scheduled = False


def update_viewer_window(event):
    loop = app.loop if app is not None and app.is_running else None

    if loop is None:
        # before the TUI starts: run the query now
        get_json(query.text)
        refresh_windows()
        return

    global waiting_query
    waiting_query = query.text
    start_waiting_query()


def start_waiting_query():
    global waiting_query, query_runs, query_started, retry_scheduled

    if waiting_query is None:
        return

    if query_started is not None:
        running_for = time.monotonic() - query_started
        if running_for < ABANDON_QUERY_SECONDS:
            # start when the running query finishes, or when it can be abandoned
            if not retry_scheduled:
                retry_scheduled = True
                app.loop.call_later(ABANDON_QUERY_SECONDS - running_for, retry_waiting_query)
            return

    query_text, waiting_query = waiting_query, None
    query_runs += 1
    run_id = query_runs
    query_started = time.monotonic()
    loop = app.loop
    with_schema = show_schema

    def work():
        done = run_query(query_text, with_schema)
        try:
            loop.call_soon_threadsafe(finish_query, run_id, done)
        except RuntimeError:
            # the TUI has exited and its event loop is closed
            pass

    threading.Thread(target=work, daemon=True).start()
    app.invalidate()


def retry_waiting_query():
    global retry_scheduled
    retry_scheduled = False
    start_waiting_query()


def finish_query(run_id, done):
    global query_started

    if run_id != query_runs:
        # an abandoned query: a newer one has started
        return

    query_started = None
    apply_result(done)
    refresh_windows()
    start_waiting_query()
    app.invalidate()


item_completer = QueryCompleter()
query = Buffer(on_text_changed=update_viewer_window,
               completer=item_completer,
               complete_while_typing=True)

kb = KeyBindings()
kb.add('c-\\')(focus_next)


@kb.add('tab', filter=has_focus(query))
def complete_query(event):
    """
    Fill in the next completion. (prompt-toolkit's Tab first fills in only
    what all the completions share, which jellex shows as no change, since
    it has no completion menu.)
    """
    buffer = event.current_buffer
    if buffer.complete_state:
        buffer.complete_next()
    else:
        buffer.start_completion(select_first=True)

# Editor Window
editor_window = Window(content=BufferControl(buffer=query,
                                             lexer=PygmentsLexer(PythonLexer),
                                             focus_on_click=True),
                       allow_scroll_beyond_bottom=True,
                       left_margins=[NumberedMargin()],
                       ignore_content_width=True)
editor_scroll = ScrollablePane(show_scrollbar=True,
                               content=editor_window)
editor = Frame(title='Editor',
               body=editor_scroll)


# Viewer Window
# The Viewer and Schema can be scrolled and copied from, but not
# edited. (Setting .text from the code still works.)
viewer_window = TextArea(text=last_output,
                         read_only=True,
                         wrap_lines=False,
                         scrollbar=True,
                         focus_on_click=True,
                         lexer=PygmentsLexer(JsonLexer))
viewer = Frame(title='Viewer',
               body=viewer_window)


# Schema Window
schema_window = TextArea(text=last_schema_output,
                         read_only=True,
                         wrap_lines=False,
                         scrollbar=True,
                         focus_on_click=True,
                         lexer=PygmentsLexer(JavascriptLexer))
schema = Frame(title='Schema',
               body=schema_window)

@kb.add('c-s')
def toggle_schema(event):
    global show_schema
    show_schema = not show_schema

    # the schema is only built while the window is shown
    if show_schema and not schema_is_current:
        get_schema()
        schema_window.text = last_schema_output


# Horizontal scrolling with the mouse
HORIZONTAL_SCROLL_COLUMNS = 4

# Terminals send a sideways trackpad swipe or tilt wheel as mouse buttons 6
# and 7, which prompt-toolkit 3.0.36 does not know. Read them as Shift +
# wheel, which scrolls sideways.
_sgr_events = getattr(mouse_bindings, 'xterm_sgr_mouse_events', None)
if isinstance(_sgr_events, dict):
    _sgr_events.setdefault((66, 'M'), (MouseButton.NONE, MouseEventType.SCROLL_UP, frozenset({MouseModifier.SHIFT})))
    _sgr_events.setdefault((67, 'M'), (MouseButton.NONE, MouseEventType.SCROLL_DOWN, frozenset({MouseModifier.SHIFT})))


def enable_horizontal_scrolling(window, buffer):
    """
    Scroll the window left and right with Shift + mouse wheel, a horizontal
    wheel, or a sideways trackpad swipe. Returns a function that scrolls it
    by a number of columns (negative: to the left), for keys.

    prompt-toolkit sets the horizontal scroll on every redraw to show the
    cursor, so the scroll set with the mouse is applied after that. It is
    kept while the cursor stays where it was (vertical scrolling may move
    it), and dropped when the cursor is moved by typing, keys, or a click.
    """
    state = {'offset': None, 'cursor': None}
    default_mouse_handler = window._mouse_handler
    default_scroll = window._scroll_without_linewrapping

    def scroll_by(columns):
        start = window.horizontal_scroll if state['offset'] is None else state['offset']
        state['offset'] = max(0, start + columns)
        state['cursor'] = buffer.cursor_position

    def mouse_handler(mouse_event):
        scrolling = mouse_event.event_type in (MouseEventType.SCROLL_UP, MouseEventType.SCROLL_DOWN)
        if scrolling and MouseModifier.SHIFT in getattr(mouse_event, 'modifiers', ()):
            scroll_by(-HORIZONTAL_SCROLL_COLUMNS if mouse_event.event_type == MouseEventType.SCROLL_UP
                      else HORIZONTAL_SCROLL_COLUMNS)
            return None

        result = default_mouse_handler(mouse_event)
        if scrolling:
            state['cursor'] = buffer.cursor_position
        return result

    def scroll_without_linewrapping(ui_content, width, height):
        default_scroll(ui_content, width, height)
        if state['offset'] is None:
            return
        if buffer.cursor_position != state['cursor']:
            state['offset'] = None
            return
        widest = max((get_cwidth(line) for line in buffer.document.lines), default=0)
        state['offset'] = min(state['offset'], max(0, widest - width + 1))
        window.horizontal_scroll = state['offset']

    window._mouse_handler = mouse_handler
    window._scroll_without_linewrapping = scroll_without_linewrapping
    return scroll_by


enable_horizontal_scrolling(editor_window, query)
scroll_viewer = enable_horizontal_scrolling(viewer_window.window, viewer_window.buffer)
scroll_schema = enable_horizontal_scrolling(schema_window.window, schema_window.buffer)


@kb.add('s-left')
@kb.add('s-right')
def scroll_sideways(event):
    """
    Scroll the Viewer (or the Schema, when it has focus) left or right by
    half its width, also while typing in the Editor. For terminals that do
    not send sideways swipes, like macOS Terminal.app.
    """
    if event.app.layout.has_focus(schema_window):
        window, scroll_by = schema_window.window, scroll_schema
    else:
        window, scroll_by = viewer_window.window, scroll_viewer

    info = window.render_info
    columns = max(1, info.window_width // 2) if info else 20
    scroll_by(-columns if event.key_sequence[0].key == Keys.ShiftLeft else columns)


# Status Window
status_dimension = Dimension(min=2, max=2, preferred=2)
status_window = Window(content=FormattedTextControl(status_text),
                       height=status_dimension)
status = Frame(title=lambda: 'Status (running query...)' if query_started is not None else 'Status (F1 or Ctrl-O: help)',
               body=status_window)


# Help Window
HELP_TEXT = '''\
 F1 or Ctrl-O     Show or hide this help
 Ctrl-Q, Ctrl-C   Quit and print the jello command
 Ctrl-S           Show or hide the Schema window
 Ctrl-\\           Move focus: Editor, Viewer, Schema
 Tab              Complete key names and list indexes
 Mouse            Click to focus; wheel scrolls (Shift: sideways)
 Shift-Left/Right Scroll the Viewer (or Schema) sideways

 Editor
 Enter            New line (queries can have several lines)
 Ctrl-A, Ctrl-E   Start, end of line
 Alt-B, Alt-F     Back, forward one word
 Ctrl-K, Ctrl-U   Delete to the end, start of the line
 Ctrl-W           Delete the word before the cursor
 Ctrl-Y           Paste what was last deleted or copied
 Ctrl-_           Undo

 Viewer and Schema (read-only)
 Arrows, PgUp/Dn  Scroll
 Ctrl-Space       Start selecting (or drag in the focused window)
 Alt-W            Copy the selection, to paste in the Editor
 Esc, q, F1 or Ctrl-O closes this help'''

help_window = Window(content=FormattedTextControl(HELP_TEXT, focusable=True),
                     width=Dimension(preferred=max(len(line) for line in HELP_TEXT.splitlines()) + 1),
                     height=Dimension(preferred=len(HELP_TEXT.splitlines())))
# in the title, so the help still fits in an 80x24 terminal
help_title = (f"Help: jellex {jellex.__version__}, jello {getattr(jello, '__version__', 'unknown')}, "
              f"py {'.'.join(str(n) for n in sys.version_info[:3])}")
help_frame = Frame(title=help_title, body=help_window)

show_help = False
focus_before_help = None


@kb.add('f1')
@kb.add('c-o')
def toggle_help(event):
    global show_help, focus_before_help
    if show_help:
        close_help(event)
    else:
        show_help = True
        focus_before_help = event.app.layout.current_window
        event.app.layout.focus(help_window)


@kb.add('escape', filter=has_focus(help_window))
@kb.add('q', filter=has_focus(help_window))
def close_help(event):
    global show_help
    show_help = False
    if focus_before_help is not None:
        event.app.layout.focus(focus_before_help)


# Main Screen
root_container = HSplit(
    [
        VSplit([editor,
                HSplit([viewer,
                        ConditionalContainer(schema, filter=Condition(lambda: show_schema))]
                       )
                ]
               ),
        status
    ]
)

# the help window opens on top of the other windows
main_container = FloatContainer(
    content=root_container,
    floats=[Float(content=ConditionalContainer(help_frame, filter=Condition(lambda: show_help)))]
)

layout = Layout(main_container, focused_element=editor_window)

# Set the starting query with the cursor at the end. (insert_text() would
# start the completer, which needs a running event loop on Python 3.14+.)
query.document = Document('_')


def create_app_input():
    """
    Read keys from the terminal when the data came from STDIN. (On Windows,
    prompt-toolkit already reads from the console when STDIN is a pipe.)
    """
    if not data_from_stdin or sys.platform == 'win32':
        return None

    # Open the terminal's own device (e.g. /dev/ttys003) rather than /dev/tty:
    # the macOS event loop (kqueue) cannot wait on /dev/tty and fails with
    # "OSError: [Errno 22] Invalid argument".
    tty_path = '/dev/tty'
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream.isatty():
                tty_path = os.ttyname(stream.fileno())
                break
        except (AttributeError, ValueError, OSError):
            pass

    try:
        return create_input(open(tty_path))
    except OSError as e:
        print(f'jellex: There is no terminal to read keys from:\n        {e}', file=sys.stderr)
        sys.exit(1)


# Application
app = Application(key_bindings=kb,
                  layout=layout,
                  input=create_app_input(),
                  mouse_support=True,
                  full_screen=True)


@kb.add('c-c')
@kb.add('c-q')
def exit_(event):
    """Pressing Ctrl-Q or Ctrl-C will exit the user interface."""
    event.app.exit(result=query.text)


def main():
    result = app.run()
    result = result.replace("'", '"').strip()

    # -l: print generator results as they are produced, like the Viewer does
    # -e: start with no data, as jellex did
    flags = ('l' if response_is_generator else '') + ('e' if empty_data else '')
    jello_cmd = f'jello -{flags}' if flags else 'jello'

    if result == '' or result == '_':
        print(f"Your query:\n\n{jello_cmd} _\n")
    elif '\n' in result:
        print(f"Your query:\n\n{jello_cmd} '\\\n{result}'\n")
    else:
        print(f"Your query:\n\n{jello_cmd} '{result}'\n")


if __name__ == '__main__':
    main()
