import copy
import hashlib
import unittest
from unittest.mock import patch

from coach import fps_utility_coverage as coverage


SOURCE = '''def act(obs):
    if obs["me"].get("throw_ready") == -100:
        return {"throw_state": "prime"}
    return {}
'''
PLAN = {'measurement': {'id': 'utility:protected_entries'}}


class UtilityCoverageTests(unittest.TestCase):
    def test_counts_only_match_reproduced_cases_and_keep_the_original_verdict(self):
        rows = [{'name': 'entry-0', 'releases': 0}, {'name': 'entry-1', 'releases': 3}]
        initial = {'ok': False, 'reasons': ['unmeasured'], 'utility_comparison': {'gain': False},
                   'utility_entry': {'candidate': {'cases': rows}}}
        before = copy.deepcopy(initial)
        result = coverage.attach(initial, SOURCE, {}, PLAN)
        self.assertEqual(initial, before)
        self.assertEqual(result['ok'], before['ok'])
        self.assertEqual(result['reasons'], before['reasons'])
        detail = result['utility_comparison']['source_coverage']
        self.assertEqual(detail['source_sha256'], hashlib.sha256(SOURCE.encode()).hexdigest())
        self.assertEqual([s['line'] for s in detail['sites']], [2, 3])
        first, second = detail['cases']
        self.assertGreater(first['counts'][0][0], 0)
        self.assertEqual(first['counts'][0][1], 0)
        self.assertEqual(first['counts'][1], [0, None])
        self.assertEqual(second, {'name': 'entry-1', 'status': 'outcome_mismatch'})

    def test_ordinary_and_passing_jobs_make_no_extra_evaluator_call(self):
        initial = {'ok': False, 'utility_comparison': {'gain': False},
                   'utility_entry': {'candidate': {'cases': [{'name': 'entry-0'}]}}}
        with patch.object(coverage.subprocess, 'run') as worker:
            for result, plan in ((initial, None), ({**initial, 'ok': True}, PLAN),
                                 ({**initial, 'utility_comparison': {'gain': True}}, PLAN)):
                self.assertIs(coverage.attach(result, SOURCE, {}, plan), result)
            worker.assert_not_called()
