"""Named, local development probes available to the FPS planner."""
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile


# The two gaps occurred in recorded development observations. Acceptance keeps
# the original 69-tick fixture and a separate set of observed gap timings.
SCENARIOS = {"cue_refresh_30_ticks": 30, "cue_refresh_36_ticks": 36}
SCENARIOS['blocked_corridor_recovery']=None


def run(scenario, source, book, half_view):
    from coach.fps_evaluation import EvidenceUnavailable
    from coach.strategies import render

    if not isinstance(scenario, str) or scenario not in SCENARIOS:
        raise ValueError("Unknown FPS development scenario")
    if scenario!='blocked_corridor_recovery' and (type(half_view) not in (int, float) or not 0 < half_view <= math.pi):
        return {"scenario": scenario, "status": "unavailable",
                "reason": "No view-angle calibration from a verified development trace"}
    strategy = render(book)
    with tempfile.TemporaryDirectory(prefix="fps-development-") as directory:
        root = Path(directory)
        from coach.bundle import write_fps_candidate
        write_fps_candidate(root,source,book)
        try:
            done = subprocess.run([sys.executable, "-I", __file__, scenario, str(half_view or .95)],
                                  cwd=root, capture_output=True, text=True, timeout=15, check=True)
            result = json.loads(done.stdout.splitlines()[-1])
        except (subprocess.SubprocessError, ValueError, IndexError, OSError) as exc:
            raise EvidenceUnavailable("FPS development scenario could not complete") from exc
    return {"scenario": scenario, "status": "measured", "half_view_rad": half_view,
            "source_sha256": hashlib.sha256(source.encode()).hexdigest(),
            "strategy_sha256": hashlib.sha256(strategy.encode()).hexdigest(), **result}


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from fps_encounters import refresh_audit
    from gate_fps import load_agent

    if sys.argv[1]=='blocked_corridor_recovery':
        from fps_navigation import audit
        print(json.dumps(audit(load_agent(Path.cwd()))))
    else:
        gap = SCENARIOS[sys.argv[1]]
        measured = refresh_audit(load_agent(Path.cwd()), float(sys.argv[2]), gap_ticks=gap)
        print(json.dumps({"cue_gap_ticks": gap, "cases": len(measured["cases"]),
                          "acquired": measured["acquired"], "acquisition_steps": measured["acquisition_steps"],
                          "diagnostic_examples": measured["diagnostic_examples"][:2],
                          "observation_basis": "Only coarse stereo cues reach the policy. Target bearings in the diagnostics are evaluator geometry.",
                          "step_ticks": 3, "observations_after_cue": 30}))
