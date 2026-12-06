#!/usr/bin/env python3

import asyncio
import gc
import time
import unittest

from tests.helpers import DATA_FILE, HAS_PTY, Tui, cli

SLOW = '__import__("time").sleep({}) or _.num'


class FakeApp:
    """Stands in for the running Application: its event loop and invalidate()"""

    def __init__(self, loop):
        self.loop = loop
        self.is_running = True
        self.invalidated = 0

    def invalidate(self):
        self.invalidated += 1


class BackgroundQueryTests(unittest.TestCase):

    def setUp(self):
        self.c = cli()
        self.c.show_schema = False
        self.c.get_json('_')
        self.loop = asyncio.new_event_loop()
        self.saved = (self.c.app, self.c.ABANDON_QUERY_SECONDS)
        self.c.app = FakeApp(self.loop)
        self.c.query_started = None
        self.c.waiting_query = None
        self.c.retry_scheduled = False

    def tearDown(self):
        self.c.app, self.c.ABANDON_QUERY_SECONDS = self.saved
        self.c.show_schema = False
        self.c.query_started = None
        self.c.waiting_query = None
        self.c.retry_scheduled = False
        self.loop.close()

    def request(self, text):
        """What typing does: ask for a query to run"""
        self.c.waiting_query = text
        self.c.start_waiting_query()

    def run_until_idle(self, timeout=10):
        async def wait():
            end = time.monotonic() + timeout
            while self.c.query_started is not None or self.c.waiting_query is not None or self.c.retry_scheduled:
                if time.monotonic() > end:
                    raise AssertionError('the query did not finish')
                await asyncio.sleep(0.01)
        self.loop.run_until_complete(wait())

    def run_for(self, seconds):
        self.loop.run_until_complete(asyncio.sleep(seconds))

    def status(self):
        return ''.join(text for _, text in self.c.status_text)

    def test_result_arrives(self):
        self.request('_.num')
        self.run_until_idle()
        self.assertEqual('5', self.c.last_output)
        self.assertEqual('5', self.c.viewer_window.text)
        self.assertEqual('items: 1\nitem size: 1', self.status())
        self.assertGreater(self.c.app.invalidated, 0)

    def test_does_not_wait_for_the_query(self):
        start = time.monotonic()
        self.request(SLOW.format(1))
        self.assertLess(time.monotonic() - start, 0.5)
        self.assertIsNotNone(self.c.query_started)
        self.run_until_idle()
        self.assertEqual('5', self.c.last_output)

    def test_text_typed_while_a_query_runs_is_one_query(self):
        runs = self.c.query_runs
        self.request(SLOW.format(0.5))
        for text in ('_.f', '_.fo', '_.foo', '_.flag'):
            self.request(text)
        self.run_until_idle()
        self.assertEqual(runs + 2, self.c.query_runs)
        self.assertEqual('true', self.c.last_output)

    def test_slow_query_is_abandoned_for_newer_text(self):
        self.c.ABANDON_QUERY_SECONDS = 0.3
        start = time.monotonic()
        self.request(SLOW.format(3))
        self.run_for(0.1)
        self.request('_.flag')
        self.run_until_idle()
        self.assertLess(time.monotonic() - start, 2)
        self.assertEqual('true', self.c.last_output)

    def test_abandoned_result_is_ignored(self):
        self.c.ABANDON_QUERY_SECONDS = 0.2
        self.request(SLOW.format(0.8))
        self.run_for(0.05)
        self.request('_.flag')
        self.run_until_idle()
        # the abandoned query finishes later: its result must not replace the newer one
        self.run_for(1.2)
        self.assertEqual('true', self.c.last_output)

    def test_slow_query_is_not_abandoned_without_newer_text(self):
        self.c.ABANDON_QUERY_SECONDS = 0.1
        self.request(SLOW.format(0.5))
        self.run_until_idle()
        self.assertEqual('5', self.c.last_output)

    def test_error_keeps_last_good_output(self):
        self.request('_.num')
        self.run_until_idle()
        self.request('1/0')
        self.run_until_idle()
        self.assertEqual('ZeroDivisionError:\ndivision by zero', self.status())
        self.assertEqual('5', self.c.last_output)

    def test_schema_while_shown(self):
        self.c.show_schema = True
        self.request('_.foo[1]')
        self.run_until_idle()
        self.assertTrue(self.c.schema_is_current)
        self.assertEqual('_ = {};\n_.name = "b";\n_.n = 2;', self.c.schema_window.text)

    def test_schema_shown_while_the_query_runs(self):
        self.request(SLOW.format(0.3))
        self.c.show_schema = True
        self.run_until_idle()
        self.assertTrue(self.c.schema_is_current)
        self.assertEqual('_ = 5;', self.c.last_schema_output)

    def test_status_title(self):
        title = self.c.status.title
        self.assertEqual('Status (F1 or Ctrl-O: help)', title())
        self.request(SLOW.format(0.3))
        self.assertEqual('Status (running query...)', title())
        self.run_until_idle()
        self.assertEqual('Status (F1 or Ctrl-O: help)', title())


class RunQueryTests(unittest.TestCase):

    def setUp(self):
        self.c = cli()
        self.c.show_schema = False
        self.c.get_json('_')

    def test_changes_no_shared_state(self):
        names = ('last_output', 'last_schema_output', 'status_text', 'response', 'response_is_generator',
                 'display_data', 'schema_is_current')
        before = {name: getattr(self.c, name) for name in names}
        done = self.c.run_query('_.foo', True)
        self.assertEqual(before, {name: getattr(self.c, name) for name in names})
        self.assertEqual('_ = [];', done['schema'].splitlines()[0])

    def test_error(self):
        done = self.c.run_query('1/0', False)
        self.assertEqual(['error'], list(done))


class LargeDataTests(unittest.TestCase):

    def setUp(self):
        self.c = cli()

    def test_loaded_data_is_frozen_for_the_garbage_collector(self):
        self.assertGreater(gc.get_freeze_count(), 0)

    def test_index_completions_are_limited(self):
        from prompt_toolkit.document import Document
        self.c.query.document = Document('list(range(5000))')
        completions = self.c.get_completions()
        self.assertEqual(self.c.MAX_INDEX_COMPLETIONS, len(completions))
        self.assertEqual('[999]', completions[-1])
        self.c.query.document = Document('_')


@unittest.skipUnless(HAS_PTY, 'needs a pseudo-terminal')
class TuiTests(unittest.TestCase):

    def start(self):
        self.tui = Tui([DATA_FILE])
        self.addCleanup(self.tui.close)
        return self.tui

    def test_typing_does_not_wait_for_a_slow_query(self):
        tui = self.start()
        tui.key('backspace')
        start = time.monotonic()
        # each keystroke used to wait for the query: 20 seconds per keystroke
        # once the query is complete. Typing takes about 2 seconds, more on a
        # slow CI runner.
        tui.type('__import__("time").sleep(20) or 1 + 1')
        self.assertEqual("jello '__import__(\"time\").sleep(20) or 1 + 1'", tui.quit())
        self.assertLess(time.monotonic() - start, 10)

    def test_running_query_is_shown(self):
        tui = self.start()
        tui.key('backspace')
        mark = tui.mark()
        tui.type('__import__("time").sleep(3) or 1')
        self.assertTrue(tui.wait_for('running query', start=mark, timeout=2))

    def test_endless_query_does_not_freeze(self):
        tui = self.start()
        tui.key('backspace')
        tui.type('sum(1 for _ in iter(int, 1))')
        tui.read(0.5)
        for _ in range(len('sum(1 for _ in iter(int, 1))')):
            tui.key('backspace')
        tui.type('_.num')
        start = time.monotonic()
        self.assertEqual("jello '_.num'", tui.quit())
        self.assertLess(time.monotonic() - start, 3)


if __name__ == '__main__':
    unittest.main()
