"""
Shared test helpers.

jellex.cli reads its arguments and data, and builds the TUI, when it is
imported. In-process tests import it once with the fixture file (cli()).
Tests of startup run it in a subprocess (run_startup()), and tests of the
TUI drive the real program in a pseudo-terminal (Tui).
"""

import contextlib
import io
import json
import os
import re
import select
import subprocess
import sys
import tempfile
import threading
import time

import jello

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fixtures')
DATA_FILE = os.path.join(FIXTURES, 'data.json')
LINES_FILE = os.path.join(FIXTURES, 'lines.json')
BAD_FILE = os.path.join(FIXTURES, 'bad.json')

JELLO_VERSION = tuple(int(n) for n in re.findall(r'\d+', jello.__version__)[:2])
HAS_PTY = sys.platform != 'win32'


def cli():
    """
    Import jellex.cli with the fixture file, once. Its Application gets
    prompt-toolkit's dummy input and output: the test runner may have no
    terminal (on Windows, creating the console output then fails), and these
    tests do not draw the TUI.
    """
    if 'jellex.cli' not in sys.modules:
        from prompt_toolkit.application import create_app_session
        from prompt_toolkit.input import DummyInput
        from prompt_toolkit.output import DummyOutput

        saved_argv = sys.argv
        sys.argv = ['jellex', DATA_FILE]
        try:
            with create_app_session(input=DummyInput(), output=DummyOutput()), \
                    contextlib.redirect_stderr(io.StringIO()):
                import jellex.cli  # noqa: F401
        finally:
            sys.argv = saved_argv

    return sys.modules['jellex.cli']


class Event:
    """A stand-in for a key press event, for key binding handlers that only use event.app"""
    def __init__(self, app=None):
        self.app = app


# Imports jellex.cli with the given arguments and writes its state as JSON
# to the file named by JELLEX_TEST_OUT. A file, not STDOUT: STDOUT may be
# the pseudo-terminal.
_STARTUP_SCRIPT = '''
import json, os, sys
sys.argv = ['jellex'] + json.loads(os.environ['JELLEX_TEST_ARGS'])
if os.environ.get('JELLEX_TEST_NO_DOTMAP'):
    # like jello 2.1.0 without the shim: only jellex's import of it fails
    import jello.lib
    sys.modules['jello.dotmap'] = None
import jellex.cli as c
app_input = c.app.input
state = {
    'jdata': c.jdata,
    'empty_data': c.empty_data,
    'data_from_stdin': c.data_from_stdin,
    'input_name': getattr(getattr(app_input, 'stdin', None), 'name', None),
    'dotmap_module': c.DotMap.__module__,
    'legacy_dotmap': c.LEGACY_DOTMAP is not None,
}
with open(os.environ['JELLEX_TEST_OUT'], 'w') as f:
    json.dump(state, f)
'''


def run_startup(args, stdin=None, controlling_tty=True, tty_stdout=False, env=None):
    """
    Import jellex.cli in a subprocess, as `jellex ARGS` would start.

    stdin:            bytes to pipe in, 'tty' for a terminal, or None for /dev/null
    controlling_tty:  give the process a controlling terminal (for /dev/tty)
    tty_stdout:       make STDOUT and STDERR the terminal too

    Returns (returncode, stderr text, state dict or None, tty path or None).
    """
    import pty
    import fcntl
    import termios

    master, slave = pty.openpty()
    tty_path = os.ttyname(slave)
    out_file = tempfile.NamedTemporaryFile(suffix='.json', delete=False)
    out_file.close()

    def setup_child():
        os.setsid()
        if controlling_tty:
            fcntl.ioctl(slave, termios.TIOCSCTTY, 0)

    child_env = dict(os.environ, JELLEX_TEST_ARGS=json.dumps(args), JELLEX_TEST_OUT=out_file.name)
    child_env.update(env or {})

    if stdin == 'tty':
        stdin_arg, input_bytes = slave, None
    elif stdin is None:
        stdin_arg, input_bytes = subprocess.DEVNULL, None
    else:
        stdin_arg, input_bytes = subprocess.PIPE, stdin

    # Keep reading the terminal while the child runs. On macOS a session
    # leader that exits waits for its terminal output to drain, even when
    # killed: if nothing reads it, the child never exits.
    stop_draining = threading.Event()

    def drain():
        while not stop_draining.is_set():
            ready, _, _ = select.select([master], [], [], 0.05)
            if ready:
                try:
                    os.read(master, 65536)
                except OSError:
                    return

    drainer = threading.Thread(target=drain, daemon=True)
    drainer.start()
    try:
        proc = subprocess.run([sys.executable, '-c', _STARTUP_SCRIPT],
                              input=input_bytes,
                              stdin=stdin_arg if input_bytes is None else None,
                              stdout=slave if tty_stdout else subprocess.PIPE,
                              stderr=slave if tty_stdout else subprocess.PIPE,
                              preexec_fn=setup_child,
                              pass_fds=(slave,),
                              env=child_env,
                              timeout=60)
        stderr = '' if tty_stdout else proc.stderr.decode('utf-8', 'replace')
        state = None
        with open(out_file.name) as f:
            text = f.read()
            if text:
                state = json.loads(text)
        return proc.returncode, stderr, state, tty_path
    finally:
        stop_draining.set()
        drainer.join()
        os.close(master)
        os.close(slave)
        os.unlink(out_file.name)


ANSI_ESCAPE = re.compile(r'\x1b(\[[0-9;?<>=]*[ -/]*[@-~]|[@-Z\\-_]|\][^\x07]*\x07|[()][0-9A-B])')

KEYS = {
    'backspace': b'\x7f',
    'tab': b'\t',
    'enter': b'\r',
    'escape': b'\x1b',
    'f1': b'\x1bOP',
    'c-a': b'\x01',
    'c-c': b'\x03',
    'c-e': b'\x05',
    'c-k': b'\x0b',
    'c-o': b'\x0f',
    'c-q': b'\x11',
    'c-s': b'\x13',
    'c-space': b'\x00',
    'c-y': b'\x19',
    'c-\\': b'\x1c',
    'alt-w': b'\x1bw',
    'down': b'\x1b[B',
}


class Tui:
    """
    Run jellex in a pseudo-terminal, as a person would: type keys, look at
    the screen text, quit, and read what it printed on exit.
    """

    def __init__(self, args, stdin_file=None, rows=40, cols=120):
        import pty
        import fcntl
        import termios
        import struct

        self.output = b''
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.environ['TERM'] = 'xterm'
            if stdin_file:
                file_fd = os.open(stdin_file, os.O_RDONLY)
                os.dup2(file_fd, 0)
            os.execv(sys.executable, [sys.executable, '-m', 'jellex.cli'] + args)

        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack('HHHH', rows, cols, 0, 0))
        self.wait_for('Status', timeout=30)

    def read(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            ready, _, _ = select.select([self.fd], [], [], 0.02)
            if ready:
                try:
                    chunk = os.read(self.fd, 65536)
                except OSError:
                    return
                if not chunk:
                    return
                self.output += chunk

    def text(self, start=0):
        """Everything drawn since `start` (a mark()), without escape codes"""
        return ANSI_ESCAPE.sub('', self.output[start:].decode('utf-8', 'replace'))

    def mark(self):
        return len(self.output)

    def wait_for(self, text, start=0, timeout=10):
        """
        Wait until text is drawn. prompt-toolkit only redraws the characters
        that changed, so look for text that is new on the screen.
        """
        end = time.time() + timeout
        while time.time() < end:
            if text in self.text(start):
                return True
            self.read(0.05)
        return text in self.text(start)

    def type(self, text):
        for ch in text:
            os.write(self.fd, ch.encode())
            self.read(0.03)
        self.read(0.3)

    def key(self, name):
        os.write(self.fd, KEYS.get(name, name.encode()))
        self.read(0.3)

    def quit(self, key='c-q', timeout=20):
        """Quit and return the query that jellex printed on exit"""
        os.write(self.fd, KEYS[key])
        end = time.time() + timeout
        while time.time() < end:
            self.read(0.05)
            pid, status = os.waitpid(self.pid, os.WNOHANG)
            if pid:
                self.read(0.2)
                self.exit_code = os.waitstatus_to_exitcode(status) if hasattr(os, 'waitstatus_to_exitcode') else status
                text = self.text()
                if 'Your query:' not in text:
                    return None
                return text.split('Your query:', 1)[1].strip().replace('\r\n', '\n')
        os.kill(self.pid, 9)
        os.waitpid(self.pid, 0)
        raise AssertionError('jellex did not exit')

    def close(self):
        try:
            os.kill(self.pid, 9)
            os.waitpid(self.pid, 0)
        except (ProcessLookupError, ChildProcessError):
            pass
        try:
            os.close(self.fd)
        except OSError:
            pass
