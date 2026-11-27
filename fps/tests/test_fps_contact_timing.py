import unittest

from coach.fps_contact_timing import VisibilityTiming, evidence


class ContactTimingTests(unittest.TestCase):
    def test_first_visible_intervals_and_censored_rounds_remain_separate(self):
        sample = VisibilityTiming()
        def observe(round_id, tick, visible, *, planted=False, alive=True):
            sample.step({'side': 'defend', 'phase': 'live', 'round_tick': tick, 'round_index': round_id,
                         'bomb': {'state': 'planted' if planted else 'unknown'},
                         'me': {'alive': alive}, 'visible': [{}] if visible else []})
        for row in [(0, 360, False), (0, 363, True), (0, 366, True), (0, 369, False), (0, 372, True),
                    (1, 360, False), (1, 363, False)]:
            observe(*row)
        observe(1, 366, True, alive=False)
        observe(2, 580, False, planted=True)
        observe(2, 586, True, planted=True)
        result = sample.summary({'match_id': 'a', 'seat': 4, 'sha256': 'hash'}, 'map')
        pre = result['cohorts']['defend_preplant']
        self.assertEqual((pre['alive_rounds'], pre['visible_rounds'], pre['no_visible_rounds']), (2, 1, 1))
        self.assertEqual(pre['first_visible_s']['p50'], .05)
        self.assertEqual(pre['first_visible_spell_s']['p50'], .05)
        self.assertEqual(pre['no_visible_alive_observed_s']['p50'], .05)
        self.assertEqual(result['cohorts']['defend_planted']['first_visible_s']['p50'], .1)
        focus = {'match_id': 'a', 'seat': 4, 'training': {'status': 'verified', 'match_id': 'a', 'seat': 4, 'sha256': 'hash'},
                 'public_analysis': {'status': 'verified', 'match_id': 'a', 'our_seat': 4, 'map': {'id': 'map'},
                                     'own_observed': {'first_visible_timing': result}}}
        self.assertEqual(evidence(focus), result)
        self.assertEqual(evidence(dict(focus, seat=5))['status'], 'unavailable')
        focus['training']['sha256'] = 'different'
        self.assertEqual(evidence(focus)['status'], 'unavailable')
