"""Self-contained regression tests for FPS pre-upload fixes 4-5."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from coach import fps_live_budget, fps_plan, fps_plan_guidance, fps_plan_workflow, loop
from coach.strategies import render


MAP = 'borgo-r3-v54'


@pytest.fixture
def schema4(monkeypatch):
    book = fps_plan.migrate_map_book({'name': 'test', 'thesis': 'test', 'map_profiles': {
        MAP: {'default_site': 'A', 'expect_site': 'B'},
        'dust2-cs2-v54': {'default_site': 'B', 'expect_site': 'A'},
    }})
    members = {
        'agent.py': b'def init(context): pass\ndef act(observation): return {}\n',
        'strategy.py': render(book).encode(),
        'nav_budget.py': b'# protected fixture\n',
    }
    archive = fps_plan._archive(members)
    digest = fps_plan._sha(archive)
    reference = fps_plan.Reference(
        archive, members, book,
        fps_plan._identity(archive, members, book, {'bundle_sha256': digest, 'agx_version_id': 'v4'}, 4),
    )
    monkeypatch.setattr(fps_plan, 'plan_reference', lambda schema, *, study=None: reference)
    return reference


def _players(*, own_seat=0, own_kills=19, own_deaths=17, own_dmg=2057.47, peer_kills=14, peer_dmg=1500.0, top_enemy=22):
    players = []
    for seat in range(10):
        if seat == own_seat:
            players.append({
                'seat': seat, 'kills': own_kills, 'deaths': own_deaths, 'assists': 3,
                'hp_damage': own_dmg, 'opening_kills': 3, 'opening_deaths': 1, 'deaths_without_firing': 2,
            })
        elif seat // 5 == own_seat // 5:
            players.append({
                'seat': seat, 'kills': peer_kills, 'deaths': 16, 'assists': 2,
                'hp_damage': peer_dmg, 'opening_kills': 1, 'opening_deaths': 2, 'deaths_without_firing': 2,
            })
        else:
            players.append({
                'seat': seat, 'kills': top_enemy if seat == 5 else 15, 'deaths': 15, 'assists': 1,
                'hp_damage': 1800.0, 'opening_kills': 2, 'opening_deaths': 2, 'deaths_without_firing': 1,
            })
    return players


def _focus(match_id='m-hltv', *, seat=0, round_wins=(12, 12), players=None):
    return {
        'match_id': match_id,
        'seat': seat,
        'team': seat // 5,
        'status': 'succeeded',
        'round_wins': list(round_wins),
        'training': {'status': 'verified', 'match_id': match_id, 'seat': seat},
        'public_analysis': {
            'status': 'verified',
            'match_id': match_id,
            'our_seat': seat,
            'players': players if players is not None else _players(own_seat=seat),
        },
    }


def test_first_contact_stall_ignores_transient_and_wide_turn_contacts():
    """Fix #4: f53268b5 round 9 (54.5 deg / 0.30s) and round 14 (0.05s) do not trigger stalls."""
    round_9_wide_turn = {
        'round': 9, 'side': 'T', 'won': True,
        'first_contact': {
            'horizontal_range_m': 70.2, 'yaw_error_deg': 54.5,
            'weapon_ready_on_first_visible': True, 'continuous_visible_s': 0.30,
        },
    }
    round_14_glimpse = {
        'round': 14, 'side': 'T', 'won': False,
        'first_contact': {
            'horizontal_range_m': 7.1, 'yaw_error_deg': 6.7,
            'weapon_ready_on_first_visible': True, 'continuous_visible_s': 0.05,
        },
    }
    aligned_stall = {
        'round': 4, 'side': 'CT', 'won': False,
        'first_contact': {
            'horizontal_range_m': 14.0, 'yaw_error_deg': 10.0,
            'weapon_ready_on_first_visible': True, 'continuous_visible_s': 0.25,
        },
    }
    wide_long_stall = {
        'round': 6, 'side': 'T', 'won': False,
        'first_contact': {
            'horizontal_range_m': 18.0, 'yaw_error_deg': 60.0,
            'weapon_ready_on_first_visible': True, 'continuous_visible_s': 0.50,
        },
    }
    fired_round = {**aligned_stall, 'first_fire_request_s': 1.2}
    unready_round = {
        'round': 8, 'side': 'T',
        'first_contact': {
            'horizontal_range_m': 10.0, 'yaw_error_deg': 5.0,
            'weapon_ready_on_first_visible': False, 'continuous_visible_s': 0.40,
        },
    }

    assert not fps_plan_workflow._first_contact_stalled(round_9_wide_turn)
    assert not fps_plan_workflow._first_contact_stalled(round_14_glimpse)
    assert fps_plan_workflow._first_contact_stalled(aligned_stall)
    assert fps_plan_workflow._first_contact_stalled(wide_long_stall)
    assert not fps_plan_workflow._first_contact_stalled(fired_round)
    assert not fps_plan_workflow._first_contact_stalled(unready_round)


def test_propose_distinguishes_false_first_contact_from_sustained_stall(monkeypatch, schema4):
    """Fix #4 end-to-end: brief/wide no-fire rounds return no_change, sustained stalls return manual_review."""
    cfg = SimpleNamespace(omlx_url='local', omlx_model='test', omlx_key='')
    focus = _focus('match-r1', round_wins=(13, 4))
    monkeypatch.setattr(fps_plan_workflow, 'hosted_context', lambda _state, f, ref: {
        'status': 'verified_runtime_observation', 'match_id': f['match_id'], 'seat': 0,
        'version_id': 'v4', 'source_hash': ref.identity['bundle_sha256'], 'sha256': 'trace',
        'round_wins': f['round_wins'],
    })
    monkeypatch.setattr(fps_live_budget, '_verified_release_trace', lambda _focus: 'verified trace')
    monkeypatch.setattr(loop, 'chat_json', Mock())

    benign_review = {
        'map_id': MAP,
        'own_live_rounds': [
            {'round': 9, 'side': 'T', 'won': True, 'first_contact': {
                'horizontal_range_m': 70.2, 'yaw_error_deg': 54.5,
                'weapon_ready_on_first_visible': True, 'continuous_visible_s': 0.30,
            }},
            {'round': 14, 'side': 'T', 'won': False, 'first_contact': {
                'horizontal_range_m': 7.1, 'yaw_error_deg': 6.7,
                'weapon_ready_on_first_visible': True, 'continuous_visible_s': 0.05,
            }},
        ],
    }
    monkeypatch.setattr(fps_plan_guidance, 'match_review', lambda *_args: benign_review)
    cand, _, hosted, decision = fps_plan_workflow.propose(cfg, {'A': {}, 'B': {}}, None, focus)
    assert cand is None and decision == 'no_change'
    assert 'foundation_review' not in hosted

    real_stall_review = {
        'map_id': MAP,
        'own_live_rounds': [
            {'round': 2, 'side': 'T', 'won': False, 'first_contact': {
                'horizontal_range_m': 12.0, 'yaw_error_deg': 8.0,
                'weapon_ready_on_first_visible': True, 'continuous_visible_s': 0.30,
            }},
            {'round': 5, 'side': 'CT', 'won': False, 'first_contact': {
                'horizontal_range_m': 15.0, 'yaw_error_deg': 52.0,
                'weapon_ready_on_first_visible': True, 'continuous_visible_s': 0.55,
            }},
        ],
    }
    monkeypatch.setattr(fps_plan_guidance, 'match_review', lambda *_args: real_stall_review)
    cand, _, hosted, decision = fps_plan_workflow.propose(cfg, {'A': {}, 'B': {}}, None, focus)
    assert cand is None and decision == 'manual_review'
    assert hosted['foundation_review']['evidence_rounds'] == [2, 5]


def test_hltv_contribution_metrics_and_caution_gate():
    """Fix #5: float hp_damage works and caution reflects win + strong K/D & ADR."""
    strong_draw_focus = _focus('draw-strong', round_wins=(12, 12),
                               players=_players(own_kills=19, own_deaths=17, own_dmg=2057.47))
    b_strong_draw = fps_plan_workflow.contribution(strong_draw_focus)
    assert b_strong_draw['team_leading_damage'] is True
    assert b_strong_draw['team_leading_kills'] is True
    assert b_strong_draw['rounds_played'] == 24
    assert b_strong_draw['adr'] == pytest.approx(85.73, abs=0.02)
    assert b_strong_draw['kd_ratio'] == pytest.approx(19 / 17, abs=0.01)
    assert b_strong_draw['strong_hltv'] is True
    assert fps_plan_workflow._caution_needed('draw', b_strong_draw) is True

    weak_draw_focus = _focus('draw-weak', round_wins=(12, 12),
                             players=_players(own_kills=8, own_deaths=18, own_dmg=1200.0,
                                              peer_kills=16, peer_dmg=1700.0))
    b_weak_draw = fps_plan_workflow.contribution(weak_draw_focus)
    assert b_weak_draw['team_leading_damage'] is False
    assert b_weak_draw['is_top_frag'] is False
    assert b_weak_draw['strong_hltv'] is False
    assert b_weak_draw['kd_ratio'] < 0.90
    assert b_weak_draw['adr'] < 65.0
    assert fps_plan_workflow._caution_needed('draw', b_weak_draw) is False

    # Unverified draw keeps cautious behavior for legacy/partial focus inputs.
    assert fps_plan_workflow._caution_needed('draw', {'status': 'unavailable'}) is True

    # Strong individual loss (high K/D + high ADR without even needing top-frag) enables caution.
    strong_loss_focus = _focus('loss-strong', round_wins=(10, 13),
                               players=_players(own_kills=22, own_deaths=17, own_dmg=2116.0,
                                                peer_kills=23, peer_dmg=2200.0, top_enemy=25))
    b_strong_loss = fps_plan_workflow.contribution(strong_loss_focus)
    assert b_strong_loss['is_top_frag'] is False
    assert b_strong_loss['team_leading_kills'] is False
    assert b_strong_loss['strong_hltv'] is True
    assert fps_plan_workflow._caution_needed('loss', b_strong_loss) is True

    weak_loss_focus = _focus('loss-weak', round_wins=(7, 13),
                             players=_players(own_kills=10, own_deaths=18, own_dmg=1100.0,
                                              peer_kills=15, peer_dmg=1600.0))
    b_weak_loss = fps_plan_workflow.contribution(weak_loss_focus)
    assert b_weak_loss['strong_hltv'] is False
    assert fps_plan_workflow._caution_needed('loss', b_weak_loss) is False

    # Wins always require caution regardless of individual stats.
    assert fps_plan_workflow._caution_needed('win', b_weak_loss) is True


def test_experimental_publication_allows_dominating_paired_gain_but_blocks_regressions():
    """Follow-up Fix #3: dominating paired gains publish in experimental mode without same-map repeat."""
    dominating = {
        'admissible': True,
        'gain': True,
        'summary': {
            'opponent_free_objective_gain': True,
            'worse_pairs': [],
            'lost_completions': [],
            'lost_defuses_after_setup': [],
            'material_retake_regressions': [],
            'opening_survival': {
                'gain': True,
                'cohorts': [{'matched': 1, 'gains': 1, 'regressions': 0}],
            },
        },
    }
    assert fps_plan_workflow._strong_paired_gain(dominating) is True
    assert fps_plan_workflow.publication_policy_issue(
        {'caution': True, 'corroborated': False}, dominating, experimental=True) is None
    assert fps_plan_workflow.publication_policy_issue(
        {'caution': True, 'corroborated': False}, dominating, experimental=False) is not None

    # Mixed/regressing gain stays blocked even in experimental mode.
    mixed = {
        **dominating,
        'summary': {**dominating['summary'], 'opponent_free_objective_gain': False, 'worse_pairs': ['molo:carrier:standard']},
    }
    assert fps_plan_workflow._strong_paired_gain(mixed) is False
    assert fps_plan_workflow.publication_policy_issue(
        {'caution': True, 'corroborated': False}, mixed, experimental=True) is not None

    # Non-gaining or inadmissible candidates stay blocked even in experimental mode.
    assert fps_plan_workflow.publication_policy_issue(
        {'caution': True, 'corroborated': False}, {**dominating, 'gain': False}, experimental=True) is not None
    assert fps_plan_workflow.publication_policy_issue(
        {'caution': False, 'corroborated': False}, {**dominating, 'admissible': False}, experimental=True) is not None
