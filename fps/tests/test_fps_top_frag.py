from copy import deepcopy
import unittest

from coach import fps_top_frag


MAP = {'id': 'audit-fixture', 'sites': [{'id': 'A', 'center': [0, 0, 0], 'radius': 4}]}
MATCH_ID = '08b5ac2d-313b-436e-b93f-b5f9b2855336'


def event(event_type, tick, round_index=0, **fields):
    return {'type': event_type, 'match_tick': tick, 'round_index': round_index, **fields}


def round_start(index, tick, attacking_team):
    return event('round_start', tick, index, attack_team=attacking_team,
                 defend_team=1 - attacking_team, buy_freeze_end_tick=tick + 15)


def bullet(tick, player, target, round_index=0, hp_damage=10, part=None):
    return event('hit', tick, round_index, kind='bullet', player=player,
                 target=target, hp_damage=hp_damage, part=part)


def frame(tick, *, round_index=0, seen=False, yaw=0., speed=0.):
    players = [
        {'seat': seat, 'alive': True, 'x': 12. if seat >= 5 else 0., 'y': 0., 'z': 0.,
         'yaw': yaw if seat == 0 else 0., 'vx': speed if seat == 0 else 0., 'vy': 0.}
        for seat in range(10)
    ]
    visible = [[seat] for seat in range(10)]
    if seen:
        visible[0].append(5)
    return {'match_tick': tick, 'round_index': round_index, 'phase': 'live',
            'players': players, 'visible': visible}


def audit(events, frames=()):
    step = fps_top_frag.TopFragAudit(events, MAP, 0, physics_hz=60, frame_hz=24)
    for sample in frames:
        step.step(sample)
    return step.summary()


def player(report, seat=0):
    return next(row for row in report['players'] if row['seat'] == seat)


def engagement(shot_tick=76, contact_tick=77):
    return [round_start(0, 0, 0), event('fire', shot_tick, player=0, weapon='rifle'),
            bullet(contact_tick, 0, 5), event('kill', 83, killer=0, target=5),
            event('round_end', 90, round_winner=0, round_wins=[1, 0]),
            event('match_end', 90, match_winner=0, round_wins=[1, 0])]


def approach():
    hidden = [frame(tick) for tick in (60, 63, 65, 68, 70, 73)]
    return [*hidden, frame(75, seen=True), frame(78, seen=True, speed=5.)]


class FPSTopFragTests(unittest.TestCase):
    def test_head_hit_and_finishing_hit_counts_by_side_and_weapon(self):
        events = [
            round_start(0, 0, 0),
            event('fire', 40, player=0, weapon='ak47', pellet=0),
            event('fire', 40, player=0, weapon='ak47', pellet=1),
            event('fire', 40, player=1, weapon='pistol'),
            bullet(40, 0, 4, part='head'),
            bullet(40, 0, 5, part='head', hp_damage=0),
            bullet(40, 0, 5, part='head'),
            event('kill', 40, killer=0, target=5),
            event('fire', 50, player=0, weapon='ak47'),
            event('fire', 50, player=0, weapon='pistol'),
            bullet(50, 0, 6, part='upper'),
            event('kill', 50, killer=0, target=6),
            event('round_end', 70, round_winner=0, round_wins=[1, 0]),
            round_start(1, 100, 1),
            event('fire', 145, 1, player=0, weapon='m4a1'),
            bullet(145, 0, 5, 1, part='lower'),
            event('kill', 145, 1, killer=0, target=5),
            event('round_end', 170, 1, round_winner=0, round_wins=[2, 0]),
            event('match_end', 170, 1, match_winner=0, round_wins=[2, 0]),
        ]
        report = player(audit(events, [frame(35), frame(140, round_index=1)]))
        for aim, expected in (
            (report['aim'], (3, 1, 3, 1)),
            (report['by_side']['T']['aim'], (2, 1, 2, 1)),
            (report['by_side']['CT']['aim'], (1, 0, 1, 0)),
        ):
            self.assertEqual(tuple(aim[key] for key in ('enemy_bullet_hits', 'enemy_head_hits',
                'bullet_kills_with_known_hit_location', 'headshot_kills')), expected)
        self.assertEqual(report['aim']['by_weapon'], {
            'ak47': {'enemy_bullet_hits': 1, 'enemy_head_hits': 1},
            'm4a1': {'enemy_bullet_hits': 1, 'enemy_head_hits': 0},
        })

    def test_kill_attribution_requires_unique_damage_from_the_killer_on_the_kill_tick(self):
        for reason, hits in (
            ('prior tick', [bullet(39, 0, 5, part='head')]),
            ('different attacker', [bullet(40, 0, 5, part='head'), bullet(40, 1, 5, part='upper')]),
            ('two hits', [bullet(40, 0, 5, part='head'), bullet(40, 0, 5, part='upper')]),
            ('non-bullet', [event('hit', 40, player=0, target=5, kind='grenade', hp_damage=15)]),
            ('unknown part', [bullet(40, 0, 5)]),
            ('zero HP damage', [bullet(40, 0, 5, hp_damage=0, part='head')]),
            ('no damage', []),
        ):
            with self.subTest(reason=reason):
                events = [round_start(0, 0, 0), *hits, event('kill', 40, killer=0, target=5),
                          event('round_end', 70, round_winner=0, round_wins=[1, 0]),
                          event('match_end', 70, match_winner=0, round_wins=[1, 0])]
                report = player(audit(events, [frame(35)]))
                self.assertEqual(report['kills'], 1)
                self.assertEqual(report['aim']['bullet_kills_with_known_hit_location'], 0)
                self.assertEqual(report['aim']['headshot_kills'], 0)

    def test_finishing_attribution_uses_event_order_within_tick(self):
        events = [round_start(0, 0, 0), event('kill', 40, killer=0, target=5),
                  bullet(40, 0, 5, part='head'),
                  event('round_end', 70, round_winner=0, round_wins=[1, 0]),
                  event('match_end', 70, match_winner=0, round_wins=[1, 0])]
        aim = player(audit(events, [frame(35)]))['aim']
        self.assertEqual(aim['enemy_head_hits'], 1)
        self.assertEqual(aim['bullet_kills_with_known_hit_location'], 0)
        self.assertEqual(aim['headshot_kills'], 0)

    def test_tied_enemy_kill_leaders_and_side_swap(self):
        events = [
            round_start(0, 0, 0),
            event('buy', 3, seat=1, kind='galilar'),
            event('kill', 40, killer=1, target=2),
            event('kill', 43, killer=1, target=3),
            bullet(50, 0, 4),
            bullet(54, 0, 5, hp_damage=0),
            bullet(56, 5, 0),
            bullet(58, 0, 5),
            event('kill', 60, killer=1, target=5),
            event('kill', 65, killer=1, target=6),
            event('round_end', 70, round_winner=0, round_wins=[1, 0]),
            round_start(1, 100, 1),
            bullet(150, 0, 5, 1),
            event('kill', 154, 1, killer=5, target=0),
            event('plant_complete', 157, 1),
            event('kill', 159, 1, killer=5, target=1),
            event('round_end', 170, 1, round_winner=0, round_wins=[2, 0]),
            event('match_end', 170, 1, match_winner=0, round_wins=[2, 0]),
        ]
        self.assertEqual(audit(events, [frame(30)])['status'], 'unavailable')
        summary = audit(events, [frame(30), frame(130, round_index=1)])
        self.assertEqual(summary['status'], 'observed_public_top_frag')
        self.assertEqual(summary['top_frag_seats'], [1, 5])
        self.assertEqual(summary['own_seat'], 0)
        self.assertEqual(summary['round_wins'], [2, 0])
        own = player(summary)
        self.assertEqual((own['kills'], own['deaths']), (0, 1))
        self.assertEqual(own['by_side']['T']['bullet_contact_rounds'], 1)
        self.assertEqual(own['by_side']['T']['first_bullet_hit_rounds'], 0)
        self.assertEqual(own['by_side']['CT']['first_bullet_hit_rounds'], 1)
        self.assertEqual(player(summary, 1)['by_side']['T']['purchases'], {'galilar': 1})
        self.assertEqual(player(summary, 5)['by_side']['T']['kills_after_plant'], 1)
        for leader_seat in (1, 5):
            leader = player(summary, leader_seat)
            self.assertEqual(leader['kills'], 2)
            self.assertEqual(leader['by_side']['T']['rounds'], 1)
            self.assertEqual(leader['by_side']['T']['opening_kills'], 1)
            self.assertEqual(leader['by_side']['T']['multi_kill_rounds'], 1)
            self.assertEqual(leader['by_side']['CT']['kills'], 0)

    def test_contiguous_hidden_window_and_latest_pre_fire_frame(self):
        summary = audit(engagement(), approach())
        role = player(summary)['by_side']['T']
        self.assertEqual(role['pre_aim_sampled'], 1)
        self.assertEqual(role['pre_aim_aligned'], 1)
        self.assertEqual(role['first_fire_sampled'], 1)
        self.assertEqual(role['first_fire_settled'], 1)
        self.assertEqual(role['first_fire_weapons'], {'rifle': 1})
        self.assertEqual(role['first_site_before_damage'], {'A': 1})

    def test_poor_alignment_is_measured_and_reported(self):
        frames = approach()
        frames[2]['players'][0]['yaw'] = 0.6
        role = player(audit(engagement(), frames))['by_side']['T']
        self.assertEqual(role['pre_aim_sampled'], 1)
        self.assertEqual(role['pre_aim_aligned'], 0)

    def test_gap_or_unknown_visibility_does_not_count_as_a_hidden_window(self):
        with_gap = [f for f in approach() if f['match_tick'] != 68]
        missing_view = approach()
        missing_view[3].pop('visible')
        for frames in (with_gap, missing_view):
            with self.subTest(ticks=[f['match_tick'] for f in frames]):
                role = player(audit(engagement(), frames))['by_side']['T']
                self.assertEqual(role['pre_aim_sampled'], 0)
                self.assertEqual(role['pre_aim_aligned'], 0)
                self.assertEqual(role['first_fire_sampled'], 1)

    def test_future_frame_cannot_sample_first_fire(self):
        role = player(audit(engagement(), [frame(78, seen=True)]))['by_side']['T']
        self.assertEqual(role['first_fire_sampled'], 0)
        self.assertEqual(role['first_fire_settled'], 0)
        self.assertEqual(role['first_fire_weapons'], {'rifle': 1})

    def test_planning_evidence_requires_verified_same_match_seat_and_sources(self):
        top_frag = audit(engagement(), approach())
        focus = {'match_id': MATCH_ID, 'seat': 0, 'status': 'succeeded', 'public_analysis': {
            'status': 'verified', 'match_id': MATCH_ID, 'our_seat': 0, 'seat': 0,
            'map': {'id': MAP['id']}, 'top_frag': top_frag,
            'source_files': {name: {'sha256': 'f' * 64} for name in ('events', 'static', 'frames')},
        }}
        original = deepcopy(focus)
        compact = fps_top_frag.planning_evidence(focus)
        self.assertEqual(compact['match_id'], MATCH_ID)
        self.assertEqual(compact['source_sha256'], {name: 'f' * 64 for name in ('events', 'static', 'frames')})
        self.assertNotIn('rounds', player(compact))
        self.assertEqual(player(compact)['aim'], player(top_frag)['aim'])
        self.assertEqual(focus, original)
        for changed in ({'status': 'preparing'}, {'match_id': 'another-match'}, {'our_seat': 1},
                        {'map': {'id': 'another-map'}}, {'source_files': {'events': {'sha256': 'bad'}}}):
            with self.subTest(changed=changed):
                mismatched = {**focus, 'public_analysis': {**focus['public_analysis'], **changed}}
                self.assertIsNone(fps_top_frag.planning_evidence(mismatched))


if __name__ == '__main__':
    unittest.main()
