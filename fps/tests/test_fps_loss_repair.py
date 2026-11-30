"""Portable package and action-contract checks using independently authored data.

The complete reviewed executable and recorded observations remain local operator
inputs. These tests do not reproduce a private package in source, fixtures, or
encoded form. Exact-package qualification is reported separately in the repair
document.
"""
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import zipfile

import pytest

from coach import fps_loss_repair as repair
from coach import fps_loss_repair_combat as combat
from coach import fps_loss_repair_navigation as navigation
from coach.bundle import _write


# A small authored controller boundary, not an excerpt from the private agent.
# It makes work, failure handling, a late override, and cleanup independently
# observable while the production finalizer is inserted into the real boundary.
CALLER = '''
def _has_primary(me):
    return bool(me.get('weapons') and me['weapons'][0])

def act(observation):
    try:
        try:
            action = _choose(observation)
        except WaitForRoute:
            action = {'move_forward': 0.}
        except RuntimeError:
            action = {}
        action = _override(observation, action)
        return action
    finally:
        _finish()
'''


def live_observation(**me):
    return {"phase": "live", "side": "attack", "round_index": 0, "match_tick": 100,
            "round_tick": 100, "visible": [], "bomb": {"state": "held"},
            "me": {"alive": True, "x": 0., "y": 0., "z": 0., "grounded": True,
                   "weapons": [{"id": "galilar"}, {"id": "glock"}, {"id": "knife"}], **me}}


def controller(source=None, choose=None, override=None):
    class WaitForRoute(Exception):
        pass

    cleaned = []
    namespace = {
        "MEM": {}, "WaitForRoute": WaitForRoute,
        "_choose": choose or (lambda obs: {}),
        "_override": override or (lambda obs, action: action),
        "_finish": lambda: cleaned.append(True),
    }
    exec(source if source is not None else repair._finalize_returns(CALLER), namespace)
    return namespace, cleaned


def synthetic_archive(source=CALLER, *, names=repair.MEMBERS):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in names:
            # Deliberately non-runtime payloads: package preservation must not
            # depend on interpreting or silently substituting helper contents.
            data = source.encode() if name == "agent.py" else ("Synthetic member: " + name).encode()
            _write(archive, name, data)
    return buffer.getvalue()


@pytest.fixture
def synthetic_package(monkeypatch):
    original = synthetic_archive()
    # Isolate package mechanics from tactical transforms. Production hash
    # constants remain strict; only this test's scoped fixture binds synthetic
    # input identities. The combat/navigation modules have their own tests.
    monkeypatch.setattr(repair, "BASELINE_BUNDLE_SHA256", hashlib.sha256(original).hexdigest())
    monkeypatch.setattr(repair, "BASELINE_SOURCE_SHA256", hashlib.sha256(CALLER.encode()).hexdigest())
    monkeypatch.setattr(combat, "transform", lambda source: source)
    monkeypatch.setattr(navigation, "transform", lambda source: source)
    return original


def test_production_gates_reject_unreviewed_source_and_archive():
    with pytest.raises(ValueError, match="exact reviewed v87 archive"):
        repair.build(synthetic_archive())
    with pytest.raises(ValueError, match="exact reviewed v87 agent"):
        repair.apply(CALLER)


def test_source_gate_is_independent_of_archive_gate(synthetic_package, monkeypatch):
    changed = synthetic_archive(CALLER + "\n# Different executable\n")
    monkeypatch.setattr(repair, "BASELINE_BUNDLE_SHA256", hashlib.sha256(changed).hexdigest())
    with pytest.raises(ValueError, match="exact reviewed v87 agent"):
        repair.build(changed)


def test_package_changes_only_agent_and_is_deterministic(synthetic_package):
    pin = Path(__file__).resolve().parents[1] / "coach" / "fps_plan_runtime_lock.json"
    original_pin = pin.read_bytes()
    original_bytes = bytes(synthetic_package)
    bundle, manifest = repair.build(synthetic_package)
    assert repair.build(synthetic_package) == (bundle, manifest)
    assert synthetic_package == original_bytes and pin.read_bytes() == original_pin
    assert manifest["status"] == "local_candidate"
    assert manifest["official_deployment"] is False
    assert manifest["changed_members"] == ["agent.py"]
    with zipfile.ZipFile(io.BytesIO(synthetic_package)) as before, zipfile.ZipFile(io.BytesIO(bundle)) as after:
        assert before.namelist() == after.namelist() == list(repair.MEMBERS)
        for name in before.namelist():
            if name == "agent.py":
                assert before.read(name) != after.read(name)
                policy, cleaned = controller(after.read(name).decode())
                assert policy["act"](live_observation()) == {"weapon_slot": 0}
                assert cleaned == [True]
            else:
                assert before.read(name) == after.read(name)
        assert manifest["candidate"]["bundle_sha256"] == hashlib.sha256(bundle).hexdigest()
        assert manifest["candidate"]["members"] == {
            name: hashlib.sha256(after.read(name)).hexdigest() for name in after.namelist()}


def test_unexpected_archive_member_is_rejected(synthetic_package, monkeypatch):
    changed = synthetic_archive(names=(*repair.MEMBERS, "unexpected.py"))
    monkeypatch.setattr(repair, "BASELINE_BUNDLE_SHA256", hashlib.sha256(changed).hexdigest())
    with pytest.raises(ValueError, match="Unexpected members"):
        repair.build(changed)


@pytest.mark.parametrize("action", [
    {}, {"move_forward": 0., "move_right": 0.}, {"yaw_rate": .4},
    {"use": "plant", "move_forward": 0.}, {"use": "defuse", "move_right": 0.},
    {"reload": True}, {"throw_state": "release", "throw": "flashbang"},
])
def test_final_boundary_preserves_controls_and_supplies_primary(action):
    before = deepcopy(action)
    policy, cleaned = controller(choose=lambda obs: action)
    assert policy["act"](live_observation()) == {**before, "weapon_slot": 0}
    assert action == before and cleaned == [True]


@pytest.mark.parametrize("slot", [0, 1, 2])
def test_explicit_selection_from_late_override_is_preserved(slot):
    policy, cleaned = controller(override=lambda obs, action: {**action, "weapon_slot": slot})
    assert policy["act"](live_observation()) == {"weapon_slot": slot}
    assert cleaned == [True]


def test_pistol_round_and_non_live_actions():
    policy, _ = controller()
    assert policy["act"](live_observation(weapons=[None, {"id": "usp"}])) == {"weapon_slot": 1}
    for obs in (live_observation(alive=False), {**live_observation(), "phase": "buy"},
                {**live_observation(), "phase": "post"}):
        action = {"buy": "armor"}
        policy["_choose"] = lambda obs: action
        assert policy["act"](obs) is action


@pytest.mark.parametrize("kind", ["planning", "exception"])
def test_caught_failures_still_finalize_and_cleanup(kind):
    policy, cleaned = controller()

    def fail(obs):
        if kind == "planning":
            raise policy["WaitForRoute"]()
        raise RuntimeError("synthetic controller failure")

    policy["_choose"] = fail
    action = policy["act"](live_observation())
    assert action["weapon_slot"] == 0 and not action.get("fire")
    assert cleaned == [True]


def test_missing_slot_does_not_introduce_a_weapon_draw_cycle():
    # An independently authored command sequence and the public action default,
    # without recorded inventory, positions, ticks, or target trajectories.
    raw = [{"move_forward": 0.}, {"weapon_slot": 0}, {"move_right": .25}]
    policy, _ = controller()
    explicit = []
    for action in raw:
        policy["_choose"] = lambda obs, value=action: value
        explicit.append(policy["act"](live_observation()))

    def selections(actions):
        return [0, *(action.get("weapon_slot", 1) for action in actions)]

    def draws(actions):
        values = selections(actions)
        return sum(before != after for before, after in zip(values, values[1:]))

    assert draws(raw) == 3
    assert draws(explicit) == 0


def test_changed_final_return_shape_fails_closed():
    ambiguous = "def act(observation):\n    if observation: return {}\n    return {}\n"
    with pytest.raises(ValueError, match="final action boundary"):
        repair._finalize_returns(ambiguous)


def test_cli_requires_an_explicit_operator_archive(tmp_path, capsys):
    output = tmp_path / "unwritten"
    with pytest.raises(SystemExit) as raised:
        repair.main(["--output", str(output)])
    assert raised.value.code == 2
    assert "--reference" in capsys.readouterr().err
    assert not output.exists()


def test_cli_writes_only_the_supplied_candidate(synthetic_package, tmp_path, capsys):
    reference = tmp_path / "reference.zip"
    reference.write_bytes(synthetic_package)
    output = tmp_path / "candidate"
    assert repair.main(["--reference", str(reference), "--output", str(output)]) == 0
    candidate, manifest = repair.build(synthetic_package)
    assert reference.read_bytes() == synthetic_package
    assert (output / "candidate.zip").read_bytes() == candidate
    assert json.loads((output / "manifest.json").read_text()) == manifest
    with zipfile.ZipFile(io.BytesIO(candidate)) as archive:
        assert (output / "agent.py").read_bytes() == archive.read("agent.py")
    assert json.loads(capsys.readouterr().out)["status"] == "local_candidate"


def test_size_limit_splits_helpers_into_sibling_module(monkeypatch):
    padded = CALLER + "\n" + combat.BODY_TRACKING.lstrip() + "\n" + navigation.SUPPORT_REDIRECT.lstrip()
    monkeypatch.setattr(repair, "MAX_SOURCE_FILE_BYTES", len(padded.encode()) - 1)
    trimmed, helper_bytes = repair._split_helpers_for_size_limit(padded)
    assert helper_bytes is not None
    assert len(trimmed.encode()) < len(padded.encode())
    assert "import fps_loss_repair_helpers as _lr" in trimmed
    assert b"def visible_body_drift(" in helper_bytes
    assert b"def support_redirect(" in helper_bytes
    assert b"def approach_ray(" in helper_bytes
