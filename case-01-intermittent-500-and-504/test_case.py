"""Checks the behaviour of the case, and that the published table and log match the code."""
import json
import unittest
from pathlib import Path

from api import BOOKS, accepts_gzip, running
from sync import MONTH, QUARTER, YEAR, matrix, status, sync, windows


class CaseTest(unittest.TestCase):
    def setUp(self):
        context = running()
        self.server = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        self.port = self.server.server_port

    def test_missing_header_is_the_only_difference_between_500_and_200(self):
        self.assertEqual(status(self.port, MONTH, False), 500)
        self.assertEqual(status(self.port, MONTH, True), 200)

    def test_header_does_not_fix_the_timeout(self):
        self.assertEqual(status(self.port, YEAR, False), 504)
        self.assertEqual(status(self.port, YEAR, True), 504)

    def test_pagination_helps_only_when_the_window_is_small_enough(self):
        self.assertEqual(status(self.port, QUARTER, True), 504)
        self.assertEqual(status(self.port, QUARTER, True, page_size=100), 200)
        self.assertEqual(status(self.port, YEAR, True, page_size=100), 504)

    def test_working_sync_reads_every_record_once(self):
        ids = [book['id'] for book in sync(self.port)]
        self.assertEqual(len(ids), len(BOOKS))
        self.assertEqual(set(ids), {book['id'] for book in BOOKS})
        self.assertEqual({entry['status'] for entry in self.server.log}, {200})

    def test_windows_do_not_overlap_or_leave_gaps(self):
        parts = list(windows(*YEAR, 31))
        self.assertEqual((parts[0][0], parts[-1][1]), YEAR)
        for before, after in zip(parts, parts[1:]):
            self.assertEqual((after[0] - before[1]).days, 1)

    def test_accept_encoding(self):
        for header in ('gzip', 'gzip, deflate, br', 'GZIP;q=0.5', '*'):
            self.assertTrue(accepts_gzip(header), header)
        for header in (None, '', 'identity', 'gzip;q=0', 'br'):
            self.assertFalse(accepts_gzip(header), header)

    def test_explicit_gzip_wins_over_wildcard_in_any_order(self):
        for header in ('*;q=0, gzip', 'gzip, *;q=0', 'identity, *;q=0, gzip;q=1'):
            self.assertTrue(accepts_gzip(header), header)
        for header in ('*, gzip;q=0', 'gzip;q=0, *', 'br, *, gzip;q=0'):
            self.assertFalse(accepts_gzip(header), header)

    def test_published_table_and_log_match_the_code(self):
        here = Path(__file__).parent
        table = '\n'.join('| ' + ' | '.join(map(str, row)) + ' |' for row in matrix(self.port))
        self.assertIn(table, (here / 'README.md').read_text(encoding='utf-8'))
        saved = [json.loads(line) for line in (here / 'api.log').read_text(encoding='utf-8').splitlines()]
        self.assertEqual(saved, self.server.log)


class WindowValidationTest(unittest.TestCase):
    def test_nonpositive_days_raise_before_yielding(self):
        for days in (0, -1):
            with self.subTest(days=days):
                with self.assertRaisesRegex(ValueError, 'days must be positive'):
                    next(windows(*YEAR, days))

    def test_one_day_windows_include_each_endpoint(self):
        start, end = MONTH[0], MONTH[0].replace(day=3)
        parts = list(windows(start, end, 1))
        self.assertEqual(parts, [(start.replace(day=day), start.replace(day=day))
                                 for day in (1, 2, 3)])


if __name__ == '__main__':
    unittest.main()
