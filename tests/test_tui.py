#!/usr/bin/env python3

import os
import sys
import unittest

import jello
import jellex
from tests.helpers import DATA_FILE, HAS_PTY, JELLO_VERSION, LINES_FILE, Tui, cli


class WindowTests(unittest.TestCase):

    def setUp(self):
        self.c = cli()

    def test_viewer_and_schema_are_read_only(self):
        from prompt_toolkit.buffer import EditReadOnlyBuffer
        for window in (self.c.viewer_window, self.c.schema_window):
            self.assertTrue(window.buffer.read_only())
            with self.assertRaises(EditReadOnlyBuffer):
                window.buffer.insert_text('x')

    def test_windows_can_still_be_updated(self):
        self.c.get_json('_.num')
        self.c.viewer_window.text = self.c.last_output
        self.assertEqual('5', self.c.viewer_window.text)

    def test_help_fits_80_by_24(self):
        lines = self.c.HELP_TEXT.splitlines()
        # with the frame: 2 more rows and columns
        self.assertLessEqual(len(lines) + 2, 24)
        self.assertLessEqual(max(len(line) for line in lines) + 3, 80)
        self.assertLessEqual(len(self.c.help_title) + 6, 80 - 2)

    def test_help_title_has_versions(self):
        py_ver = '.'.join(str(n) for n in sys.version_info[:3])
        self.assertEqual(f'Help: jellex {jellex.__version__}, jello {jello.__version__}, py {py_ver}',
                         self.c.help_title)


class HorizontalScrollTests(unittest.TestCase):
    """Shift + mouse wheel, a horizontal wheel, or a sideways swipe scroll left and right"""

    WIDTH = 40

    def setUp(self):
        import asyncio
        self.c = cli()
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self.text = '\n'.join(''.join(f'{i:03d}|' for i in range(30)) for _ in range(20))
        self.c.viewer_window.text = self.text
        self.window = self.c.viewer_window.window
        self.render()

    def tearDown(self):
        import asyncio
        self.c.viewer_window.text = self.c.last_output
        self.render()
        asyncio.set_event_loop(None)
        self.loop.close()

    def render(self):
        """Set the scroll as a redraw does, and return the horizontal scroll"""
        async def draw():
            # in a running event loop, as in the TUI (newer prompt-toolkit needs one)
            content = self.window.content.create_content(self.WIDTH, 10)
            self.window._scroll(content, self.WIDTH, 10)
            return self.window.horizontal_scroll

        return self.loop.run_until_complete(draw())

    def wheel(self, down=True, shift=True, times=1):
        from prompt_toolkit.data_structures import Point
        from prompt_toolkit.mouse_events import MouseButton, MouseEvent, MouseEventType, MouseModifier
        kind = MouseEventType.SCROLL_DOWN if down else MouseEventType.SCROLL_UP
        modifiers = frozenset({MouseModifier.SHIFT}) if shift else frozenset()
        for _ in range(times):
            self.window._mouse_handler(MouseEvent(Point(0, 0), kind, MouseButton.NONE, modifiers))

    def test_scroll_right_and_left(self):
        step = self.c.HORIZONTAL_SCROLL_COLUMNS
        self.assertEqual(0, self.render())
        self.wheel(times=2)
        self.assertEqual(2 * step, self.render())
        self.wheel(down=False)
        self.assertEqual(step, self.render())

    def test_stays_in_the_text(self):
        self.wheel(down=False, times=5)
        self.assertEqual(0, self.render())
        self.wheel(times=100)
        self.assertEqual(len(self.text.splitlines()[0]) - self.WIDTH + 1, self.render())

    def test_kept_while_scrolling_vertically(self):
        self.wheel(times=2)
        self.wheel(shift=False, times=3)
        self.assertEqual(2 * self.c.HORIZONTAL_SCROLL_COLUMNS, self.render())

    def test_moving_the_cursor_shows_the_cursor_again(self):
        self.wheel(times=5)
        self.render()
        self.c.viewer_window.buffer.cursor_position = 1
        # the cursor (column 1) is in view again
        self.assertLessEqual(self.render(), 1)

    def press(self, key, schema_focused=False):
        """Shift-Left or Shift-Right, with the Editor (or the Schema) focused"""
        from prompt_toolkit.key_binding.key_processor import KeyPress
        from prompt_toolkit.keys import Keys
        schema_window = self.c.schema_window

        class Layout:
            def has_focus(self, window):
                return schema_focused and window is schema_window

        class App:
            layout = Layout()

        class KeyEvent:
            app = App()
            key_sequence = [KeyPress(Keys.ShiftLeft if key == 'left' else Keys.ShiftRight)]

        self.c.scroll_sideways(KeyEvent())

    def test_shift_arrow_keys(self):
        """Half the window width; 20 columns before the window was drawn"""
        self.press('right')
        self.assertEqual(20, self.render())
        self.press('right')
        self.assertEqual(40, self.render())
        self.press('left')
        self.assertEqual(20, self.render())

    def test_shift_arrow_keys_scroll_the_focused_schema(self):
        self.press('right', schema_focused=True)
        self.assertEqual(0, self.render())

    def test_horizontal_wheel_buttons_are_shift_wheel(self):
        """Terminals send a sideways swipe or tilt wheel as buttons 6 and 7 (codes 66 and 67)"""
        from prompt_toolkit.key_binding.bindings.mouse import xterm_sgr_mouse_events
        from prompt_toolkit.mouse_events import MouseEventType, MouseModifier
        left = xterm_sgr_mouse_events[(66, 'M')]
        right = xterm_sgr_mouse_events[(67, 'M')]
        self.assertEqual((MouseEventType.SCROLL_UP, frozenset({MouseModifier.SHIFT})), left[1:])
        self.assertEqual((MouseEventType.SCROLL_DOWN, frozenset({MouseModifier.SHIFT})), right[1:])


@unittest.skipUnless(HAS_PTY, 'needs a pseudo-terminal')
class TuiTests(unittest.TestCase):
    """The real TUI in a pseudo-terminal"""

    def start(self, args, stdin_file=None):
        self.tui = Tui(args, stdin_file=stdin_file)
        self.addCleanup(self.tui.close)
        return self.tui

    def test_query_and_exit_hint(self):
        tui = self.start([DATA_FILE])
        tui.key('backspace')
        tui.type('_.foo[0].name')
        self.assertEqual("jello '_.foo[0].name'", tui.quit())
        self.assertEqual(0, tui.exit_code)

    def test_quit_with_ctrl_c(self):
        tui = self.start([DATA_FILE])
        self.assertEqual('jello _', tui.quit('c-c'))

    def test_multi_line_query_hint(self):
        tui = self.start([DATA_FILE])
        tui.key('backspace')
        tui.type('x = _.num')
        tui.key('enter')
        tui.type('x')
        self.assertEqual("jello '\\\nx = _.num\nx'", tui.quit())

    def test_generator_hint(self):
        tui = self.start([DATA_FILE])
        tui.key('backspace')
        tui.type('(x.name for x in _.foo)')
        self.assertTrue(tui.wait_for('type: generator'))
        self.assertEqual("jello -l '(x.name for x in _.foo)'", tui.quit())

    def test_piped_data(self):
        tui = self.start([], stdin_file=LINES_FILE)
        tui.key('backspace')
        mark = tui.mark()
        tui.type('_[1]')
        self.assertTrue(tui.wait_for('"b"', start=mark))
        self.assertEqual("jello '_[1]'", tui.quit())

    def test_no_data(self):
        tui = self.start([], stdin_file='/dev/null')
        tui.key('backspace')
        tui.type('[1, 2]')
        self.assertEqual("jello -e '[1, 2]'", tui.quit())

    def test_no_data_generator(self):
        tui = self.start([], stdin_file='/dev/null')
        tui.key('backspace')
        tui.type('(x for x in range(3))')
        self.assertTrue(tui.wait_for('type: generator'))
        self.assertEqual("jello -le '(x for x in range(3))'", tui.quit())

    def test_non_string_keys_do_not_crash(self):
        tui = self.start([DATA_FILE])
        tui.key('backspace')
        tui.type('{1: 1, None: 2}')
        self.assertEqual("jello '{1: 1, None: 2}'", tui.quit())

    def test_assignment_result(self):
        if JELLO_VERSION < (2, 1):
            self.skipTest('jello 2.1.0 outputs the assigned value')
        tui = self.start([DATA_FILE])
        tui.key('backspace')
        tui.type('x = {1:1}')
        # the completer crashed here: then there was no exit hint
        tui.read(1)
        self.assertEqual("jello 'x = {1:1}'", tui.quit())

    def test_tab_completion_after_a_key_was_typed(self):
        """
        After `_.flag`, `_.f` and Tab completed nothing: the completions
        were from the last result (true), and the first Tab only filled in
        what `foo` and `flag` share
        """
        tui = self.start([DATA_FILE])
        tui.type('.flag')
        for _ in range(3):
            tui.key('backspace')
        tui.key('tab')
        self.assertEqual("jello '_.foo'", tui.quit())

    def test_tab_cycles_through_completions(self):
        tui = self.start([DATA_FILE])
        tui.type('.f')
        tui.key('tab')
        tui.key('tab')
        self.assertEqual("jello '_.flag'", tui.quit())

    def test_tab_after_a_dot(self):
        tui = self.start([DATA_FILE])
        tui.type('.num')
        for _ in range(3):
            tui.key('backspace')
        tui.key('tab')
        tui.key('tab')
        self.assertEqual("jello '_.flag'", tui.quit())

    def test_tab_after_a_partial_index(self):
        tui = self.start([DATA_FILE])
        tui.type('.foo[1')
        tui.key('tab')
        tui.type('.n')
        tui.key('tab')
        self.assertEqual("jello '_.foo[1].name'", tui.quit())

    def test_horizontal_scrolling_with_the_mouse(self):
        tui = self.start([DATA_FILE])
        # over the Viewer: Shift + wheel down, swipe right, swipe left, Shift + wheel up
        for code in (69, 67, 66, 68):
            os.write(tui.fd, f'\x1b[<{code};90;5M'.encode())
            tui.read(0.1)
        tui.type('.num')
        self.assertEqual("jello '_.num'", tui.quit())

    def test_shift_arrow_keys_do_not_change_the_query(self):
        tui = self.start([DATA_FILE])
        for code in (b'\x1b[1;2C', b'\x1b[1;2C', b'\x1b[1;2D'):
            os.write(tui.fd, code)
            tui.read(0.1)
        tui.type('.num')
        self.assertEqual("jello '_.num'", tui.quit())

    def test_help_window(self):
        for open_key, close_key in (('f1', 'q'), ('c-o', 'escape'), ('f1', 'f1'), ('c-o', 'c-o')):
            with self.subTest(open_key=open_key, close_key=close_key):
                tui = self.start([DATA_FILE])
                mark = tui.mark()
                tui.key(open_key)
                self.assertTrue(tui.wait_for('Show or hide this help', start=mark))
                self.assertIn(f'jellex {jellex.__version__}', tui.text(mark))
                tui.key(close_key)
                # typing goes to the query again, and the close key was not typed
                tui.type('.num')
                self.assertEqual("jello '_.num'", tui.quit())

    def test_schema_window(self):
        tui = self.start([DATA_FILE])
        mark = tui.mark()
        tui.key('c-s')
        self.assertTrue(tui.wait_for('_.foo[0].name = "a";', start=mark))

    def test_typing_in_viewer_changes_nothing(self):
        tui = self.start([DATA_FILE])
        tui.key('c-\\')
        tui.type('xyz')
        tui.key('backspace')
        tui.key('c-k')
        tui.key('c-\\')
        tui.type('.num')
        self.assertEqual("jello '_.num'", tui.quit())

    def test_copy_from_viewer_to_editor(self):
        tui = self.start([DATA_FILE])
        tui.key('c-\\')
        tui.key('down')
        tui.key('c-a')
        tui.key('c-space')
        tui.key('c-e')
        tui.key('alt-w')
        tui.key('c-\\')
        tui.key('c-e')
        tui.key('c-y')
        self.assertEqual('jello \'_  "foo": [\'', tui.quit())


if __name__ == '__main__':
    unittest.main()
