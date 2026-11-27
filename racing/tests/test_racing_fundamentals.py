import unittest

from coach.prompts import plan_messages
from coach.racing_fundamentals import brief


class RacingFundamentalsTest(unittest.TestCase):
    def test_contact_in_the_retirement_window_prioritizes_clearance(self):
        public = {
            'match_id': 'race', 'our_seat': 0, 'status': 'verified', 'track': {'id': 'crossover'},
            'our_result': {'race_status': 'retired', 'completed_laps': 0},
            'retirement_windows': [{'phase': 'race', 'reported_reason': 'damage',
                                    'preceding_public_samples': [{'tick': 30, 'wetness': .98}, {'tick': 60}]}],
            'our_incidents': [{'phase': 'race', 'tick': 45, 'payload': {'reason': 'contact', 's': 5788}}],
        }
        focus = {'match_id': 'race', 'seat': 0, 'public_analysis': public}
        result = brief(focus)
        self.assertEqual(result['investigate'][0], 'traffic')
        self.assertEqual(result['mechanism'], 'unresolved')
        self.assertEqual(result['approach'][0]['wetness'], .98)
        public['our_incidents'][0]['tick'] = 15
        self.assertEqual(brief(focus)['investigate'][0], 'grip')
        self.assertFalse(brief({**focus, 'seat': 1})['investigate'])

    def test_finished_race_compares_sectors_and_missing_replay_seeks_evidence(self):
        focus = {'match_id': 'race', 'seat': 3, 'public_analysis': {
            'match_id': 'race', 'our_seat': 3, 'status': 'verified',
            'our_result': {'race_status': 'finished', 'classified': True}}}
        self.assertEqual(brief(focus)['investigate'][0], 'pace')
        self.assertFalse(brief({})['investigate'])
        messages = plan_messages('racing', {}, 'example', 'loss')
        self.assertIn('front and rear reserve', messages[0]['content'])
        self.assertIn('applied control', messages[0]['content'])
