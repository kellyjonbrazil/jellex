#!/usr/bin/env python3

import os
import subprocess
import sys
import unittest

import jello
import jellex
from tests.helpers import BAD_FILE, DATA_FILE, HAS_PTY, LINES_FILE, run_startup

DATA = {'foo': [{'name': 'a', 'n': 1}, {'name': 'b', 'n': 2}], 'flag': True, 'num': 5}


class VersionTests(unittest.TestCase):

    def test_version_info(self):
        for option in ('-v', '--version'):
            # text mode: decoded as the child encoded it (on Windows, a pipe gets
            # the ANSI code page, not UTF-8), with \r\n line ends as \n
            proc = subprocess.run([sys.executable, '-m', 'jellex.cli', option],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=60)
            out = proc.stdout
            py_ver = '.'.join(str(n) for n in sys.version_info[:3])
            self.assertEqual(0, proc.returncode)
            self.assertIn(f'jellex:  Version: {jellex.__version__}\n', out)
            self.assertIn(f'jello Version: {jello.__version__}\n', out)
            self.assertIn(f'Python Version: {py_ver}\n', out)
            self.assertIn(f'Python Path: {sys.executable}\n', out)
            self.assertIn(f'Copyright: {jellex.COPYRIGHT}\n', out)

    def test_help_shows_optional_filename(self):
        proc = subprocess.run([sys.executable, '-m', 'jellex.cli', '-h'],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=60)
        self.assertEqual(0, proc.returncode)
        self.assertIn('[filename]', proc.stdout)


@unittest.skipUnless(HAS_PTY, 'needs a pseudo-terminal')
class InputTests(unittest.TestCase):

    def test_file(self):
        code, err, state, _ = run_startup([DATA_FILE])
        self.assertEqual(0, code, err)
        self.assertEqual(DATA, state['jdata'])
        self.assertFalse(state['empty_data'])
        self.assertFalse(state['data_from_stdin'])

    def test_json_lines_file(self):
        code, err, state, _ = run_startup([LINES_FILE])
        self.assertEqual(0, code, err)
        self.assertEqual([{'name': 'a'}, {'name': 'b'}], state['jdata'])

    def test_file_is_read_even_when_stdin_is_piped(self):
        code, err, state, _ = run_startup([DATA_FILE], stdin=b'[1, 2]')
        self.assertEqual(0, code, err)
        self.assertEqual(DATA, state['jdata'])
        self.assertFalse(state['data_from_stdin'])

    def test_stdin(self):
        code, err, state, _ = run_startup([], stdin=b'{"a": [1, 2]}')
        self.assertEqual(0, code, err)
        self.assertEqual({'a': [1, 2]}, state['jdata'])
        self.assertTrue(state['data_from_stdin'])
        self.assertFalse(state['empty_data'])

    def test_stdin_json_lines(self):
        code, err, state, _ = run_startup([], stdin=b'{"a": 1}\n{"a": 2}\n')
        self.assertEqual(0, code, err)
        self.assertEqual([{'a': 1}, {'a': 2}], state['jdata'])

    def test_stdin_non_ascii(self):
        code, err, state, _ = run_startup([], stdin='{"k": "é☃"}'.encode('utf-8'),
                                          env={'PYTHONIOENCODING': 'utf-8'})
        self.assertEqual(0, code, err)
        self.assertEqual({'k': 'é☃'}, state['jdata'])

    def test_empty_stdin_starts_with_no_data(self):
        for data in (b'', b'  \n\n'):
            code, err, state, _ = run_startup([], stdin=data)
            self.assertEqual(0, code, err)
            self.assertEqual({}, state['jdata'])
            self.assertTrue(state['empty_data'])

    def test_terminal_stdin_starts_with_no_data(self):
        code, err, state, _ = run_startup([], stdin='tty')
        self.assertEqual(0, code, err)
        self.assertEqual({}, state['jdata'])
        self.assertTrue(state['empty_data'])
        self.assertFalse(state['data_from_stdin'])

    def test_keys_come_from_the_terminal_device_after_piped_data(self):
        """Not /dev/tty: the macOS event loop (kqueue) cannot wait on /dev/tty"""
        code, err, state, tty_path = run_startup([], stdin=b'[1]', tty_stdout=True)
        self.assertEqual(0, code, err)
        self.assertEqual(tty_path, state['input_name'])

    def test_keys_come_from_dev_tty_when_no_output_is_a_terminal(self):
        code, err, state, _ = run_startup([], stdin=b'[1]')
        self.assertEqual(0, code, err)
        self.assertEqual('/dev/tty', state['input_name'])

    def test_piped_data_without_a_terminal(self):
        code, err, state, _ = run_startup([], stdin=b'[1]', controlling_tty=False)
        self.assertEqual(1, code)
        self.assertIn('jellex: There is no terminal to read keys from', err)
        self.assertIsNone(state)

    def test_bad_stdin(self):
        code, err, state, _ = run_startup([], stdin=b'{"1": "2"}"')
        self.assertEqual(1, code)
        self.assertEqual('jellex: STDIN was not JSON or JSON Lines.\n', err)

    def test_bad_file(self):
        code, err, state, _ = run_startup([BAD_FILE])
        self.assertEqual(1, code)
        self.assertEqual('jellex: That was not a JSON or JSON Lines file.\n', err)

    def test_missing_file(self):
        code, err, state, _ = run_startup([os.path.join(os.path.dirname(BAD_FILE), 'missing.json')])
        self.assertEqual(1, code)
        self.assertIn('jellex: There was a problem reading that file:', err)
        self.assertIn('missing.json', err)


@unittest.skipUnless(HAS_PTY, 'needs a pseudo-terminal')
class DotMapImportTests(unittest.TestCase):

    def test_starts_without_jello_dotmap(self):
        """jello 2.1.0 has no jello.dotmap module (before the shim was added)"""
        code, err, state, _ = run_startup([DATA_FILE], env={'JELLEX_TEST_NO_DOTMAP': '1'})
        self.assertEqual(0, code, err)
        self.assertEqual('jellex.cli', state['dotmap_module'])
        self.assertFalse(state['legacy_dotmap'])
        self.assertEqual(DATA, state['jdata'])


if __name__ == '__main__':
    unittest.main()
