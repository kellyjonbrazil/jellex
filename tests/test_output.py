#!/usr/bin/env python3

import random
import unittest

from jello.lib import Json, Schema, pyquery
from tests.helpers import JELLO_VERSION, Event, cli


def full_output(data):
    """What the Viewer showed before only the shown part was formatted"""
    c = cli()
    return c.cut_output(Json().create_json(data))


def full_schema(data):
    c = cli()
    return c.cut_output(Schema().create_schema(data))[0]


def random_value(rnd, depth=0):
    r = rnd.random()
    if depth < 4 and r < 0.3:
        keys = ['a', 'bb', 'long_key_name', 'é', 'x y', '"q"', '1']
        return {rnd.choice(keys) + str(i): random_value(rnd, depth + 1) for i in range(rnd.randint(0, 25))}
    if depth < 4 and r < 0.55:
        return [random_value(rnd, depth + 1) for _ in range(rnd.randint(0, 25))]
    return rnd.choice([None, True, False, rnd.randint(-10**6, 10**6), rnd.random() * 1e5, -0.0, 1e300,
                       'x' * rnd.randint(0, 300), 'tab\tnew\nline "q" \\ é ☃', ''])


class TrimTests(unittest.TestCase):

    def setUp(self):
        self.c = cli()
        self.big = [{'id': i, 'name': f'user{i}', 'tags': ['a', 'b'], 'address': {'zip': str(10000 + i)}}
                    for i in range(5000)]

    def assert_same_as_full(self, data):
        """The Viewer and Schema text of the trimmed copy is the same as of the whole data"""
        small, trimmed = self.c.trim_for_display(data)
        small_output, small_cut = self.c.cut_output(Json().create_json(small))
        output, cut = full_output(data)
        self.assertEqual(output, small_output)
        self.assertEqual(cut, trimmed or small_cut)
        self.assertEqual(full_schema(data), self.c.cut_output(Schema().create_schema(small))[0])

    def test_random_data(self):
        rnd = random.Random(1)
        truncated = 0
        for _ in range(150):
            data = random_value(rnd)
            self.assert_same_as_full(data)
            truncated += full_output(data)[1]
        # both kinds are tested
        self.assertGreater(truncated, 20)
        self.assertLess(truncated, 130)

    def test_edge_cases(self):
        cases = [{'k': 'v' * 20000}, ['s' * 9999, 1], [[[[]]]] * 5000, {}, [], 'x' * 50000, 12345, None,
                 {'a': self.big}, [self.big, self.big], self.big]
        for data in cases:
            self.assert_same_as_full(data)

    def test_query_results(self):
        for query in ('_', '_[0]', '[x.name for x in _]', '{"Array": _}', '_[100:3000]', '[_, _]'):
            self.assert_same_as_full(pyquery(self.big, query))

    def test_small_data_is_not_trimmed(self):
        data = {'a': [1, 2, {'b': 'c'}]}
        small, trimmed = self.c.trim_for_display(data)
        self.assertEqual(data, small)
        self.assertFalse(trimmed)

    def test_large_data_is_trimmed(self):
        small, trimmed = self.c.trim_for_display(self.big)
        self.assertTrue(trimmed)
        self.assertLess(len(small), 1000)

    def test_original_is_not_changed(self):
        data = [{'a': list(range(100))} for _ in range(1000)]
        self.c.trim_for_display(data)
        self.assertEqual(1000, len(data))
        self.assertEqual(list(range(100)), data[-1]['a'])

    def test_legacy_dotmap_is_kept(self):
        """jello 1.x prints a DotMap inside a new dict as {} (jello #75): the Viewer must too"""
        if self.c.LEGACY_DOTMAP is None:
            self.skipTest('jello has no legacy DotMap')
        result = pyquery({'a': [{'b': 1}]}, '{"Array": _}')
        self.assert_same_as_full(result)


class CutOutputTests(unittest.TestCase):

    def setUp(self):
        self.c = cli()

    def test_short_text(self):
        self.assertEqual(('abc\ndef', False), self.c.cut_output('abc\ndef'))

    def test_cut_at_end_of_line(self):
        text = '\n'.join(['x' * 99] * 200)
        cut, was_cut = self.c.cut_output(text)
        self.assertTrue(was_cut)
        self.assertLessEqual(len(cut), self.c.MAX_OUTPUT_CHARS)
        self.assertTrue(text.startswith(cut + '\n'))

    def test_cut_without_newline(self):
        cut, was_cut = self.c.cut_output('x' * 20000)
        self.assertTrue(was_cut)
        self.assertEqual(self.c.MAX_OUTPUT_CHARS, len(cut))


class QueryTests(unittest.TestCase):

    def setUp(self):
        self.c = cli()
        self.c.show_schema = False
        self.c.get_json('_')

    def tearDown(self):
        self.c.show_schema = False

    def status(self):
        return ''.join(text for _, text in self.c.status_text)

    def test_query(self):
        self.c.get_json('_.foo[0]')
        self.assertEqual('{\n  "name": "a",\n  "n": 1\n}', self.c.last_output)
        self.assertEqual('items: 2\nitem size: 27', self.status())
        self.assertFalse(self.c.response_is_generator)

    def test_scalar_sizes(self):
        self.c.get_json('_.foo[0].name + "bc"')
        self.assertEqual('items: 1\nitem size: 3', self.status())
        self.c.get_json('12345')
        self.assertEqual('items: 1\nitem size: 5', self.status())

    def test_truncated_status(self):
        query = '[{"n": i, "s": "x" * 20} for i in range(5000)]'
        self.c.get_json(query)
        self.assertEqual('items: 5000\nitem size: 10000+ (output truncated)', self.status())
        self.assertLessEqual(len(self.c.last_output), self.c.MAX_OUTPUT_CHARS)
        # whole lines of the full output
        full = Json().create_json(pyquery(self.c.jdata, query))
        self.assertTrue(full.startswith(self.c.last_output + '\n'))

    def test_error_keeps_last_good_output(self):
        self.c.get_json('_.foo')
        output = self.c.last_output
        self.c.get_json('1/0')
        self.assertEqual('ZeroDivisionError:\ndivision by zero', self.status())
        self.assertEqual(output, self.c.last_output)
        self.c.get_json('_.foo[')
        self.assertTrue(self.status().startswith('SyntaxError:'))
        self.assertEqual(output, self.c.last_output)

    def test_unserializable_result_keeps_last_good_output(self):
        if JELLO_VERSION >= (2, 1):
            self.skipTest('jello 2.1.0 prints any object as a string')
        self.c.get_json('_.foo')
        output = self.c.last_output
        self.c.get_json('{"a": object()}')
        self.assertEqual(output, self.c.last_output)
        self.assertNotIn('items:', self.status())

    def test_generator(self):
        self.c.get_json('(x.name for x in _.foo)')
        self.assertEqual('"a"\n"b"', self.c.last_output)
        self.assertEqual('items: 2\ntype: generator', self.status())
        self.assertTrue(self.c.response_is_generator)
        self.assertEqual(['[0]', '[1]'], self.c.get_completions())

    def test_generator_of_objects_is_json_lines(self):
        self.c.get_json('(x for x in _.foo)')
        self.assertEqual('{"name":"a","n":1}\n{"name":"b","n":2}', self.c.last_output)

    def test_empty_generator(self):
        self.c.get_json('(x for x in [])')
        self.assertEqual('', self.c.last_output)
        self.assertEqual('items: 0\ntype: generator', self.status())

    def test_endless_generator(self):
        self.c.get_json('__import__("itertools").count()')
        self.assertTrue(self.status().endswith('+\ntype: generator (more items not shown)'))
        self.assertLessEqual(len(self.c.last_output), self.c.MAX_OUTPUT_CHARS)
        self.assertTrue(self.c.last_output.startswith('0\n1\n2\n'))

    def test_generator_that_raises(self):
        self.c.get_json('_.foo')
        output = self.c.last_output
        self.c.get_json('(1/0 for x in [1])')
        self.assertEqual('ZeroDivisionError:\ndivision by zero', self.status())
        self.assertEqual(output, self.c.last_output)

    def test_yield_query(self):
        if JELLO_VERSION < (2, 0):
            self.skipTest('yield in queries is new in jello 2.0.0')
        self.c.get_json('for x in _.foo:\n    yield x.n')
        self.assertEqual('1\n2', self.c.last_output)
        self.assertTrue(self.c.response_is_generator)


class TakeGeneratorItemsTests(unittest.TestCase):

    def setUp(self):
        self.c = cli()

    def test_stops_when_the_viewer_is_full(self):
        taken = []

        def numbers():
            for i in range(100000):
                taken.append(i)
                yield 'x' * 100

        items, output, more = self.c.take_generator_items(numbers())
        self.assertTrue(more)
        self.assertLess(len(taken), 200)
        self.assertEqual(len(items), output.count('\n') + 1)

    def test_closes_the_generator(self):
        closed = []

        def numbers():
            try:
                while True:
                    yield 'x' * 1000
            finally:
                closed.append(True)

        self.c.take_generator_items(numbers())
        self.assertEqual([True], closed)

    def test_all_items(self):
        items, output, more = self.c.take_generator_items(iter([1, 'a', {'b': [2]}]))
        self.assertEqual([1, 'a', {'b': [2]}], items)
        self.assertEqual('1\n"a"\n{"b":[2]}', output)
        self.assertFalse(more)


class SchemaTests(unittest.TestCase):

    def setUp(self):
        self.c = cli()
        self.c.show_schema = False
        self.c.get_json('_')

    def tearDown(self):
        self.c.show_schema = False

    def test_not_built_while_hidden(self):
        self.c.get_json('_.foo')
        self.assertFalse(self.c.schema_is_current)

    def test_built_when_shown(self):
        self.c.get_json('_.foo[0]')
        self.c.toggle_schema(Event())
        self.assertTrue(self.c.show_schema)
        self.assertEqual('_ = {};\n_.name = "a";\n_.n = 1;', self.c.schema_window.text)

    def test_updates_while_shown(self):
        self.c.show_schema = True
        self.c.get_json('_.num')
        self.assertTrue(self.c.schema_is_current)
        self.assertEqual('_ = 5;', self.c.last_schema_output)

    def test_generator_schema(self):
        self.c.show_schema = True
        self.c.get_json('(x.n for x in _.foo)')
        self.assertEqual('_ = [];\n_[0] = 1;\n_[1] = 2;', self.c.last_schema_output)


class CompletionTests(unittest.TestCase):

    def setUp(self):
        self.c = cli()

    def tearDown(self):
        self.type_query('_')

    def type_query(self, text):
        """Set the query text as typing does: the query runs, and completions are for this text"""
        from prompt_toolkit.document import Document
        self.c.query.document = Document(text)

    def complete(self, text):
        """What Tab offers at the end of text"""
        from prompt_toolkit.completion import CompleteEvent
        from prompt_toolkit.document import Document
        self.type_query(text)
        return [x.text for x in self.c.item_completer.get_completions(Document(text), CompleteEvent())]

    def test_dict_keys(self):
        self.assertEqual(['foo', 'flag'], self.complete('_.f'))
        self.assertEqual(['num'], self.complete('_.n'))

    def test_list_indexes(self):
        self.assertEqual(['[0]', '[1]'], self.complete('_.foo['))

    def test_keys_after_a_key_was_typed(self):
        """
        Completions came from the last result that worked: after `_.flag`,
        `_.f` offered nothing, because the last result was true
        """
        self.type_query('_.flag')
        self.assertEqual(['foo', 'flag'], self.complete('_.f'))
        self.type_query('_.foo')
        self.assertEqual(['foo', 'flag'], self.complete('_.f'))

    def test_nested_path(self):
        self.assertEqual(['name', 'n'], self.complete('_.foo[1].n'))
        self.assertEqual(['name', 'n'], self.complete('_["foo"][-1].n'))
        self.assertEqual(['name', 'n'], self.complete("_['foo'] [0].n"))

    def test_path_in_an_expression(self):
        self.assertEqual(['foo', 'flag'], self.complete('len(_.f'))
        self.assertEqual(['name', 'n'], self.complete('[_.foo[0].n'))

    def test_path_not_in_the_data(self):
        self.assertEqual([], self.complete('_.nope.n'))
        self.assertEqual([], self.complete('_.num.n'))
        self.assertEqual([], self.complete('_.foo[5].n'))
        self.assertEqual([], self.complete('_.foo.n'))

    def test_other_queries_use_the_last_result(self):
        self.type_query('[x for x in _.foo][0]')
        self.assertEqual(['name'], self.complete('[x for x in _.foo][0].na'))

    def test_only_string_keys(self):
        """Keys like 1 or None crashed the completer (`x = {1:1}` in jello 2.1.0)"""
        self.type_query('{1: "a", "b": 2, None: 3, 1.5: 4}')
        self.assertEqual(['b'], self.c.get_completions())

    def test_completer_with_non_string_keys(self):
        self.type_query('[{1: "a", "bee": 2}][0]')
        self.assertEqual(['bee'], self.complete('[{1: "a", "bee": 2}][0].b'))

    def test_dot_with_nothing_after_it(self):
        self.assertEqual(['foo', 'flag', 'num'], self.complete('_.'))
        self.assertEqual(['name', 'n'], self.complete('_.foo[1].'))
        self.assertEqual(['foo', 'flag', 'num'], self.complete('len(_.'))

    def test_no_indexes_after_a_dot(self):
        self.assertEqual([], self.complete('_.foo.'))

    def test_partial_index(self):
        self.assertEqual(['[1]'], self.complete('_.foo[1'))
        self.type_query('list(range(30))')
        self.assertEqual(['[2]', '[20]', '[21]', '[22]', '[23]', '[24]', '[25]', '[26]', '[27]', '[28]', '[29]'],
                         self.complete('list(range(30))[2'))

    def test_no_indexes_for_a_dict(self):
        self.assertEqual([], self.complete('_['))

    def test_completion_replaces_only_what_was_typed(self):
        from prompt_toolkit.completion import CompleteEvent
        from prompt_toolkit.document import Document
        found = {x.text: x.start_position for x in
                 self.c.item_completer.get_completions(Document('_.fo'), CompleteEvent())}
        self.assertEqual({'foo': -2}, found)
        found = {x.text: x.start_position for x in
                 self.c.item_completer.get_completions(Document('_.'), CompleteEvent())}
        self.assertEqual({'foo': 0, 'flag': 0, 'num': 0}, found)

    def test_scalar_has_no_completions(self):
        self.type_query('5')
        self.assertEqual([], self.c.get_completions())


if __name__ == '__main__':
    unittest.main()
