"""Replay recorded observations in sequence so both agents retain their normal state."""
from copy import deepcopy
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from coach.racing_mac_runner import _agent
from coach.replay_racing import action_error

parent, candidate, raw, witness = sys.argv[1:]
witness = json.loads(witness)
lo, hi = witness['request_ticks']
counts = {'official_requests': 0, 'parent_requests': 0, 'cancelled_requests': 0,
          'final_parent_request': None, 'final_candidate_request': None}
with open(raw) as rows:
    for line in rows:
        row = json.loads(line)
        if row.get('type') == 'metadata':
            agents = [_agent(parent, Path('parent'), 'pit_parent', row),
                      _agent(candidate, Path('candidate'), 'pit_candidate', row)]
            continue
        o = row.get('observation')
        if not o:
            continue
        if o['tick'] > hi:
            break
        actions = [agent.act(deepcopy(o)) for agent, _ in agents]
        if any(errors for _, errors in agents) or any(action_error(a) for a in actions):
            raise ValueError('Invalid or fallback action during pit witness replay.')
        if lo <= o['tick'] <= hi and (row.get('action') or {}).get('pit_request') is True:
            counts['official_requests'] += 1
            if o['tick'] == hi:
                counts['final_parent_request'] = actions[0].get('pit_request')
                counts['final_candidate_request'] = actions[1].get('pit_request')
            if actions[0].get('pit_request') is True:
                counts['parent_requests'] += 1
                if actions[1].get('pit_request') is False:
                    counts['cancelled_requests'] += 1
if not counts['official_requests']:
    status, reason = 'zero_official_requests', 'No official request calls on the witness.'
elif counts['final_parent_request'] is not True:
    status, reason = 'unverified_parent_request', 'Development parent did not request this stop on the recorded observations.'
elif counts['final_candidate_request'] is not False:
    status, reason = 'pit_request_unchanged', 'The parent requested the stop but the candidate did not cancel a request on the witness.'
else:
    status, reason = 'pit_witness_passed', 'The candidate cancelled a parent request on recorded official observations; full race and legality remain unproven.'
print(json.dumps({'ok': status == 'pit_witness_passed', 'status': status, 'reason': reason, **counts}))
