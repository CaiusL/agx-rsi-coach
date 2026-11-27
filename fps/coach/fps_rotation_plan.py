"""Local CT rotation timing qualification on paired public inputs."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import hashlib
import io
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
from zipfile import ZipFile

from coach import fps_live_budget, fps_plan
from coach.bundle import ROOT
from coach.fps_tactics import base_observation
from coach.gate_fps import action_error


SCHEMA = 2
_MAP_ID = "borgo-r3-v54"
_MAP_SHA = "13b1b731bc98d42b6f3d3c63d223d91c6a8a445ebfc9246f126bff59b6394571"
_MAP_PATH = ROOT / f"state/simulators/fpssim-data/maps/{_MAP_ID}.json"
_CONTRACT_ID = "rsi-fps-5.5"
_CUE_CALL = 3
_CALLS_PER_SECOND = 20


@dataclass(frozen=True)
class RotationPlan:
    quiet_seconds: int = 18
    support_seconds: int = 5

    def __post_init__(self):
        for field in ("quiet_seconds", "support_seconds"):
            value = getattr(self, field)
            choices = fps_plan.PLAN_CHOICES[f"ct_rotate_{field}"]
            if type(value) is not int or value not in choices:
                raise ValueError(f"{field} must be an integer between {choices[0]} and {choices[-1]}")


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _package(anchor, plan):
    book = {
        **fps_plan.upgrade_book(anchor.book),
        "ct_rotate_quiet_seconds": plan.quiet_seconds,
        "ct_rotate_support_seconds": plan.support_seconds,
    }
    package = fps_plan.build(book)
    return package, fps_plan.verify(package, book=book)


@dataclass(frozen=True)
class _Case:
    name: str
    duration_s: float
    covered: bool = True
    ally_last_zone: str | None = None
    contact_delay_s: float = 0

    def expected(self, plan):
        if self.ally_last_zone is None:
            return "quiet" if self.covered and self.duration_s > plan.quiet_seconds else None
        if self.ally_last_zone == "B" and self.contact_delay_s < plan.support_seconds:
            return "ally_down"
        return None


def _cases(plan):
    defaults = RotationPlan()
    quiet_end = max(plan.quiet_seconds, defaults.quiet_seconds) + 1
    quiet_split = (plan.quiet_seconds + defaults.quiet_seconds) / 2
    support_end = max(plan.support_seconds, defaults.support_seconds)
    support_split = ((plan.support_seconds + defaults.support_seconds) / 2
                     if plan.support_seconds != defaults.support_seconds else 4)
    return [
        _Case("quiet_paired_window", quiet_split if quiet_split != defaults.quiet_seconds else quiet_split + 1),
        _Case("quiet_departure", quiet_end),
        _Case("quiet_uncovered", quiet_end, covered=False),
        _Case("observed_other_site_loss", 2, ally_last_zone="B"),
        _Case("support_paired_window", support_split + 1, covered=False, ally_last_zone="B",
              contact_delay_s=support_split),
        _Case("support_expires_during_contact", support_end + 2, covered=False, ally_last_zone="B",
              contact_delay_s=support_end + 1),
        _Case("observed_non_site_loss", support_end + 1, covered=False, ally_last_zone="mid"),
    ]


def _run(case, mapping, package, *, controlled_clock=False):
    helper_modules = {name: sys.modules.get(name) for name in fps_live_budget.HELPERS}
    dont_write = sys.dont_write_bytecode
    with TemporaryDirectory(prefix="fps-rotation-plan-") as work:
        folder = Path(work)
        with ZipFile(io.BytesIO(package)) as archive:
            archive.extractall(folder)
        try:
            start = time.process_time()
            agent = fps_live_budget._load(folder)
            if controlled_clock:
                # Geometry may resume one callback later when the worker is
                # descheduled. Compare exact action bytes on a controlled clock.
                agent.process_time = sys.modules["nav_budget"].perf_counter = lambda: 0.
            agent.init({"contract_id": _CONTRACT_ID, "seat": 0, "weights_dir": str(folder)})
            initialization = (time.process_time() - start) * 1000
            result = _sequence(agent, case, mapping)
        finally:
            sys.dont_write_bytecode = dont_write
            for name, module in helper_modules.items():
                if module is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = module
    limits = fps_live_budget.LIMITS
    result["cpu"]["initialization_ms"] = round(initialization, 4)
    result["cpu"]["ok"] = (initialization <= limits["initialization_cpu_ms"]
                            and result["cpu"]["first_ms"] <= limits["first_callback_cpu_ms"]
                            and result["cpu"]["max_post_first_ms"] <= limits["subsequent_callback_cpu_ms"]
                            and result["cpu"]["callback_total_ms"] + initialization <= limits["seat_total_cpu_ms"])
    return result


def _sequence(agent, case, mapping):
    home = next(site for site in mapping["sites"] if site["id"] == "A")
    observation = base_observation("defend")
    observation["me"].update(zip("xyz", home["center"]))
    observation.update(map=mapping, seat=0, team=0, bomb={"state": "unknown"}, teammates=[
        {"seat": 1, "alive": True, "zone": "A" if case.covered else "mid"},
        {"seat": 2, "alive": True, "zone": case.ally_last_zone or "B"},
    ])
    last_contact = _CUE_CALL + round((case.contact_delay_s - 2) * _CALLS_PER_SECOND)
    actions, calls, errors = [], [], []
    first_commit = first_departure = last_stay = None
    during_contact = False
    for step in range(round(case.duration_s * _CALLS_PER_SECOND) + 1):
        tick = 1800 + step * 3
        observation.update(match_tick=tick, round_tick=tick)
        if step == _CUE_CALL and case.ally_last_zone is not None:
            observation["teammates"][1] = {"seat": 2, "alive": False}
        has_contact = bool(case.contact_delay_s and _CUE_CALL <= step <= last_contact)
        observation["me"]["blind_ticks"] = int(has_contact)
        raw = _json(observation)
        start = time.process_time()
        action = agent.act(json.loads(raw))
        actions.append(_json(action))
        calls.append((time.process_time() - start) * 1000)
        observation.pop("map", None)
        problem = action_error(action) or ("empty action during live play" if not action else None)
        if problem:
            errors.append({"tick": tick, "problem": problem})
        state = agent.MEM.get("ct_rotation") or {}
        if not state.get("target"):
            last_stay = {"tick": tick, "action": action, "opening_site": "A"}
            continue
        during_contact |= bool(case.contact_delay_s and step < last_contact + 40)
        if first_commit is None:
            first_commit = {"tick": tick, "elapsed_s": round(step / _CALLS_PER_SECOND, 2),
                            "target": state["target"], "reason": state["reason"],
                            "planned_length_m": state["planned_length_m"], "action": action}
        if math.hypot(action.get("move_forward", 0), action.get("move_right", 0)) > .1:
            first_departure = {"tick": tick, "action": action}
            break
    return {"callbacks": len(actions), "action_sha256": _sha("\n".join(actions).encode()),
            "last_stay": last_stay, "commit": first_commit, "departure": first_departure,
            "committed_during_contact_guard": during_contact, "action_errors": errors,
            "cpu": {"first_ms": round(calls[0], 4), "max_post_first_ms": round(max(calls[1:], default=0), 4),
                    "callback_total_ms": round(sum(calls), 4)}}


def _passed(result, expected):
    commit = result["commit"]
    decision_ok = (commit is None if expected is None else
                   bool(commit and commit["reason"] == expected and commit["target"] == "B"
                        and commit["planned_length_m"] > 0 and result["departure"]))
    return decision_ok and not result["action_errors"] and not result["committed_during_contact_guard"]


def evaluate(plan: RotationPlan) -> dict:
    defaults = RotationPlan()
    changes = [field for field, value in asdict(plan).items() if value != getattr(defaults, field)]
    if len(changes) > 1:
        raise ValueError("Change one CT rotation threshold per paired experiment")
    mapping = json.loads(_MAP_PATH.read_bytes())["map"]
    if mapping["id"] != _MAP_ID or _sha(_json(mapping).encode()) != _MAP_SHA:
        raise ValueError("The paired rotation public map differs from the admitted runtime fixture")
    anchor = fps_plan.reference()
    default_package, default_identity = _package(anchor, defaults)
    candidate_package, candidate_identity = (default_package, default_identity) if plan == defaults else _package(anchor, plan)
    verdicts = []
    for case in _cases(plan):
        baseline = _run(case, mapping, anchor.bundle)
        equivalent = _run(case, mapping, default_package)
        candidate = equivalent if plan == defaults else _run(case, mapping, candidate_package)
        controlled_baseline = _run(case, mapping, anchor.bundle, controlled_clock=True)
        controlled_default = _run(case, mapping, default_package, controlled_clock=True)
        expected_default = case.expected(defaults)
        expected_candidate = case.expected(plan)
        default_actions_match = controlled_baseline["action_sha256"] == controlled_default["action_sha256"]
        verdicts.append({"fixture": asdict(case), "expected_default": expected_default,
                         "expected_candidate": expected_candidate, "baseline": baseline,
                         "v2_default": equivalent, "candidate": candidate,
                         "default_actions_match": default_actions_match,
                         "default_action_comparison": {
                             "baseline_sha256": controlled_baseline["action_sha256"],
                             "v2_default_sha256": controlled_default["action_sha256"],
                             "clock": "constant planning clocks for exact action comparison only",
                         },
                         "gameplay_passed": (_passed(baseline, expected_default) and _passed(equivalent, expected_default)
                                             and _passed(candidate, expected_candidate)
                                             and _passed(controlled_baseline, expected_default)
                                             and _passed(controlled_default, expected_default)),
                         "cpu_passed": all(row["cpu"]["ok"] for row in (baseline, equivalent, candidate))})
    decisions_changed = [row["fixture"]["name"] for row in verdicts
                         if row["expected_default"] != row["expected_candidate"] and row["gameplay_passed"]]
    return {"schema": SCHEMA, "upload_eligible": False, "competition_activation_verified": False,
            "ok": ((not changes or bool(decisions_changed)) and all(
                row["gameplay_passed"] and row["cpu_passed"] and row["default_actions_match"] for row in verdicts)),
            "changed_lever": changes[0] if changes else None, "plan": asdict(plan),
            "observed_stay_rotate_differences": decisions_changed,
            "evaluator_sha256": _sha(Path(__file__).read_bytes()), "map_id": _MAP_ID, "map_sha256": _MAP_SHA,
            "fixture_sha256": _sha(_json([row["fixture"] for row in verdicts]).encode()),
            "baseline_package": anchor.identity, "v2_default_package": default_identity,
            "candidate_package": candidate_identity, "cases": verdicts,
            "measurement": "Paired public own-seat observations at one settled CT pose; no physics or opponent simulation."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    change = parser.add_mutually_exclusive_group()
    change.add_argument("--quiet-seconds", type=int, default=18)
    change.add_argument("--support-seconds", type=int, default=5)
    values = parser.parse_args()
    try:
        verdict = evaluate(RotationPlan(values.quiet_seconds, values.support_seconds))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(verdict, indent=2, sort_keys=True))
    return 0 if verdict["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
