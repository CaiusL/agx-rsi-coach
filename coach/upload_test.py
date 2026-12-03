"""Send one prepared bundle for admission on a separate AGX account."""
import re

from coach import monitor_accounts, loop, release_preview, upload_control
from coach.agx import Agx, AgxError, loads, new_key


def _valid_id(value):
    return isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,128}', value) is not None


@upload_control.publication_cycle()
def submit(cfg, game, state, draft_id, bundle_sha256, api_key, agent_id=None):
    """Test the selected ZIP without updating coach state or publishing a version."""
    upload_control.require_allowed()
    if game not in loop.GAMES:
        raise ValueError('Choose FPS or Racing.')
    if not isinstance(api_key, str) or not re.fullmatch(r'[!-~]{1,512}', api_key):
        raise ValueError('Enter the dummy account API key.')
    live_keys = {cfg.account_key(game, slot) for game in loop.GAMES for slot in ('A', 'B')}
    live_keys.update(monitor_accounts.key(cfg, loop.STATE, game) for game in loop.GAMES)
    if api_key in live_keys:
        raise ValueError('Use an API key from a separate dummy account.')
    if agent_id and not _valid_id(agent_id):
        raise ValueError('Enter a valid dummy agent ID or leave it blank.')

    selected = release_preview.view(game, state)
    if (not selected.get('archive') or selected.get('id') != draft_id
            or selected.get('bundle_sha256') != bundle_sha256):
        raise ValueError('The selected submission changed or its prepared ZIP is unavailable.')
    blob, _, _, _ = release_preview.read_file(game, draft_id, bundle_sha256, 'bundle')
    if not loop.quota_open(cfg, api_key):
        raise ValueError('The dummy account has reached its local daily upload cap.')

    client = Agx(cfg.base_url, api_key)
    agent_id = agent_id or loop.create_agent(client, game)
    if not _valid_id(agent_id):
        raise AgxError('AGX returned an invalid test agent ID.')
    if not loop.note_upload(api_key, limit=cfg.max_uploads):
        raise ValueError('The dummy account has reached its local daily upload cap.')
    _, _, body = client.post_zip(f'/api/v1/python-submissions/agents/{agent_id}/bundles', blob, new_key())
    data = loads(body)
    submission_id = loop.find_id(data)
    if not _valid_id(submission_id):
        raise AgxError('AGX did not confirm a test bundle ID.')
    admission, _ = loop.admission_of(data)
    if admission not in ('passed', 'failed', 'rejected'):
        try:
            admission, _ = loop.poll_admission(client, submission_id)
        except AgxError:
            admission = 'pending'
    return {'agent_id': agent_id, 'submission_id': submission_id, 'admission': admission}
