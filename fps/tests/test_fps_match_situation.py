import unittest

from coach.fps_match_situation import RoundAudit, evidence


class MatchSituationTests(unittest.TestCase):
    def test_public_damage_and_own_visibility_keep_their_actual_order(self):
        events = [
            {'type': 'round_start', 'round_index': 0, 'attack_team': 1, 'buy_freeze_end_tick': 360,
             'match_tick': 0},
            {'type': 'hit', 'round_index': 0, 'player': 2, 'target': 9, 'kind': 'bullet', 'match_tick': 721},
            {'type': 'fire', 'round_index': 0, 'player': 9, 'match_tick': 731},
            {'type': 'plant_complete_detail', 'round_index': 0, 'match_tick': 900, 'site': 'B'},
            {'type': 'round_end', 'round_index': 0, 'round_winner': 1, 'match_tick': 1280,
             'reason': 'elimination'},
        ]
        audit = RoundAudit(events, 9, 60)
        sample = {'round_index': 0, 'phase': 'live', 'match_tick': 720, 'players': [
            {'seat': 9, 'x': 100., 'y': 18., 'z': 0., 'weapon_id': 'ak47'},
            {'seat': 2, 'x': 110., 'y': 67., 'z': 0., 'weapon_id': 'm4a1'},
        ]}
        audit.frame({**sample, 'match_tick': 723}, sample)
        audit.decision({'round_index': 0, 'seat': 9, 'phase': 'live', 'match_tick': 723,
                        'me': {'alive': True}, 'visible': [{'seat': 2}]})
        report = audit.summary({'sha256': 'own', 'source_hash': 'played'})
        row, = report['rounds']
        self.assertTrue(row['won'])
        self.assertEqual(row['plant'], {'site': 'B', 'tick': 900})
        self.assertEqual(row['first_visible_tick'], 723)
        self.assertEqual(row['first_bullet_hit']['tick'], 721)
        self.assertEqual(row['first_bullet_hit']['frame_age_ticks'], 1)
        self.assertTrue(row['first_bullet_hit']['before_first_visible'])
        self.assertTrue(row['first_bullet_hit']['before_own_shot'])

    def test_mismatched_own_trace_never_becomes_latest_match_evidence(self):
        focus = {'match_id': 'latest', 'seat': 9, 'training': {'sha256': 'new'},
                 'public_analysis': {'status': 'verified', 'match_id': 'latest', 'our_seat': 9,
                                     'round_situation': {'status': 'joined', 'own_trace_sha256': 'old'}}}
        self.assertEqual(evidence(focus), {'status': 'unavailable'})
