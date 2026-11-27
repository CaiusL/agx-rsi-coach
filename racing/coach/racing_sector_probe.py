"""Stop a paired Mac run at the first changed command in the target sector."""

from copy import deepcopy
import json
from pathlib import Path
import sys
from unittest.mock import patch

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from coach import racing_distance_runner as runner, racing_sector_screen
from coach.replay_racing import action_error


class ProbeComplete(Exception):
    pass


def probe(parent, candidate, track, profile, target):
    load = runner.cpu._agent
    exposure = {}
    last_lap, exit_station = max(target['laps']), target['station_m'][1]

    def paired_agent(bundle, directory, name, metadata):
        baseline, errors = load(bundle, directory, name, metadata)
        alternative, paired_errors = load(candidate, directory.parent/'paired', 'sector_probe', metadata)
        original = baseline.act

        def act(observation):
            car = observation['self']
            if car['lap'] > last_lap or (car['lap'] == last_lap and car['distance'] >= 0 and car['s'] > exit_station):
                raise ProbeComplete
            updated = alternative.act(deepcopy(observation))
            action = original(observation)
            if errors or paired_errors or (baseline._track_id, alternative._track_id) != (track, track):
                raise ValueError('A sector probe driver could not run on the requested circuit.')
            if action_error(action) or action_error(updated):
                raise ValueError('A sector probe driver returned an invalid command.')
            if racing_sector_screen.matches(observation, target):
                racing_sector_screen.record(exposure, observation, action, updated)
                if exposure[car['lap']]['changed_calls']:
                    raise ProbeComplete
            return action

        baseline.act = act
        return baseline, errors

    with patch.object(runner.cpu, '_agent', paired_agent):
        try:
            runner.simulate(parent, track, profile)
        except ProbeComplete:
            pass
    return {'profile': profile, 'laps': exposure,
            'eligible_calls': sum(row['eligible_calls'] for row in exposure.values()),
            'exercised': any(row['changed_calls'] for row in exposure.values())}


if __name__ == '__main__':
    parent, candidate, track, profile, target = sys.argv[1:]
    result = probe(Path(parent), Path(candidate), track, profile, json.loads(target))
    print(json.dumps(result, allow_nan=False))
