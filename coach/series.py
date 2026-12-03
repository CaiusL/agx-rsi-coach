"""Local counted-series numbering; platform IDs and trial evidence stay intact."""
from datetime import datetime,timezone
import re


def played_identity(game, focus):
    """Return the package fingerprint carried by this match's verified seat."""
    trace = focus.get('training') or {}
    version, source = trace.get('version_id'), trace.get('source_hash')
    if (trace.get('status') == 'verified' and trace.get('game') == game
            and trace.get('match_id') == focus.get('match_id') and trace.get('seat') == focus.get('seat')
            and type(focus.get('seat')) is int and isinstance(version, str) and version
            and isinstance(source, str) and re.fullmatch(r'[a-f0-9]{64}', source)):
        return {'version_id': version, 'bundle_sha256': source, 'source': 'verified_own_seat',
                **{field: focus[field] for field in ('account_id', 'agent_id') if focus.get(field)}}
    return None


def matches_publication(played, publication):
    """Match an authenticated own-seat export to an admitted version on its destination."""
    fields = ('account_id', 'version_id', 'bundle_sha256')
    return (all(publication.get(field) and played.get(field) == publication[field] for field in fields)
            and (not played.get('agent_id') or not publication.get('agent_id')
                 or played['agent_id'] == publication['agent_id']))


def publication_identity(attempt):
    activation = attempt.get('activation_response') or {}
    version = attempt.get('admitted_version_id')
    digest = attempt.get('bundle_sha256')
    if (attempt.get('stage') == 'published' and version and digest
            and digest == attempt.get('remote_bundle_sha256') and version == activation.get('version_id')
            and attempt.get('agent_id') and attempt.get('account_id')):
        return {'version_id': version, 'bundle_sha256': digest, 'agent_id': attempt['agent_id'],
                'account_id': attempt['account_id'], 'activated_at': attempt.get('confirmed_at'),
                'submission_id': attempt.get('submission_id')}
    return None


def played_bundles(state,game,focus,store=None):
    """Find immutable local bundles matching the verified platform identity."""
    import hashlib,json
    from pathlib import Path
    from coach.config import ROOT
    trace=(focus or {}).get('training') or {}
    if (trace.get('status')!='verified' or trace.get('game')!=game or
            trace.get('match_id')!=focus.get('match_id') or trace.get('seat')!=focus.get('seat')):
        return
    source=trace.get('source_hash');version_id=trace.get('version_id')
    if not source and not version_id:return
    identities=list((state.get('counted_series') or {}).get('releases') or [])+list(state.get('release_identities') or [])
    known=[row for row in identities if row.get('version_id')==version_id] if version_id else []
    # A verified AGX seat export can identify a locally archived racing upload
    # even when the submission was published outside the local release ledger.
    hash_bound = game == 'racing' and version_id and isinstance(source,str) and len(source)==64 and not known
    if version_id and not hash_bound and (not known or (source and not any(row.get('bundle_sha256')==source for row in known))):
        return
    allowed={row.get('draft_id') for row in known}
    root=Path(store) if store is not None else ROOT/'state/releases'
    for manifest in root.rglob('manifest.json'):
        try:
            meta=json.loads(manifest.read_text())
            if meta.get('game')!=game or (source and meta.get('bundle_sha256')!=source):continue
            if version_id and not hash_bound and meta.get('draft_id') not in allowed:continue
            if version_id and not hash_bound and not any(row.get('draft_id')==meta.get('draft_id') and
                    row.get('bundle_sha256')==meta.get('bundle_sha256') for row in known):continue
            number=meta.get('local_version')
            if type(number) is not int or number<1:continue
            archive=manifest.parent/f'{game}-v{number}.zip'
            if hashlib.sha256(archive.read_bytes()).hexdigest()!=meta.get('bundle_sha256'):continue
            yield archive,meta
        except (OSError,ValueError,TypeError,KeyError):continue


def archive_book(bundle):
    """Read the literal strategy from a reviewed archive without executing it."""
    import ast
    if bundle.getinfo('strategy.py').file_size > 1048576:
        raise ValueError('Archived strategy exceeds the source limit')
    tree = ast.parse(bundle.read('strategy.py').decode())
    values = [ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
              and any(isinstance(target, ast.Name) and target.id == 'STRATEGY' for target in node.targets)]
    if len(values) != 1 or not isinstance(values[0], dict):
        raise ValueError('Archive needs one literal strategy')
    return values[0]


def played_book(state,game,focus,store=None):
    """Recover settings only from a verified played identity and its immutable ZIP."""
    import zipfile
    found=[]
    for archive,_ in played_bundles(state,game,focus,store):
        try:
            with zipfile.ZipFile(archive) as bundle:
                found.append(archive_book(bundle))
        except (OSError,ValueError,TypeError,SyntaxError,KeyError,zipfile.BadZipFile):continue
    return found[0] if found and all(book==found[0] for book in found) else {}


def timestamp(value):
    result=datetime.fromisoformat(value.replace('Z','+00:00'))
    if result.tzinfo is None:raise ValueError('Series start requires a timezone')
    return result.astimezone(timezone.utc)


def configure(state,start_at):
    start=timestamp(start_at);identity=start.strftime('counted-%Y%m%dT%H%M%SZ')
    current=state.get('counted_series') or {}
    if current.get('id')==identity:return False
    state['counted_series']={'id':identity,'starts_at':start.isoformat(),'next_version':1,'releases':[]}
    draft=state.get('draft') or {}
    if draft:
        draft['trial_revision']=draft.get('revision');draft['revision']=1
        stamp(state,draft)
    return True


def version(state,identity):
    current=state.get('counted_series') or {}
    return next((r['version'] for r in current.get('releases',[]) if r['draft_id']==identity),current.get('next_version',1))


def stamp(state,draft):
    current=state.get('counted_series') or {}
    if current:
        draft.update(series_id=current['id'],series_version=version(state,draft.get('id')))


def admitted(state,draft):
    current=state.get('counted_series') or {}
    attempt=state.get('release_attempt') or {}
    identity=draft['id']
    provenance={'draft_id':identity,'name':draft.get('strategy',{}).get('name')}
    experiment=draft.get('experiment') or {}
    if experiment.get('catalog_id'):
        provenance.update(catalog_id=experiment['catalog_id'],catalog_scope=experiment.get('catalog_scope') or {})
    if attempt.get('stage')=='published' and attempt.get('draft_id')==identity:
        receipt=attempt.get('activation_response') or {}
        if receipt.get('version_id'):provenance['version_id']=receipt['version_id']
        if attempt.get('bundle_sha256'):provenance['bundle_sha256']=attempt['bundle_sha256']
        previous = [r for r in state.get('release_identities', [])
                    if (r.get('version_id') != provenance['version_id'] if attempt.get('game') == 'racing'
                        and provenance.get('version_id') else r.get('draft_id') != identity)]
        state['release_identities']=(previous+[provenance])[-100:]
    if not current:return
    number=version(state,identity)
    release=next((r for r in current['releases'] if r['draft_id']==identity),None)
    if release is None:
        release={'draft_id':identity,'version':number,'submission_id':state['B'].get('submission_id'),
                 'active_from':draft.get('active_from')}
        current['releases'].append(release)
        current['next_version']=number+1
    release.update({k:v for k,v in provenance.items() if v})
    stamp(state,draft)


def view(state,now=None):
    current=state.get('counted_series') or {}
    if not current:return None
    start=timestamp(current['starts_at']);now=now or datetime.now(timezone.utc)
    rows=[]
    for row in state.get('match_outcomes',[]):
        try:created=timestamp(row.get('created_at') or '')
        except (ValueError,TypeError):continue
        if created>=start and row.get('outcome') in ('win','loss','draw'):rows.append(row)
    rows.sort(key=lambda row:(timestamp(row['created_at']).timestamp(),row['match_id']))
    streak=0
    for row in reversed(rows):
        if row['outcome']!='loss':break
        streak+=1
    return {'id':current['id'],'starts_at':current['starts_at'],'phase':'counted' if now>=start else 'trial',
        'next_version':current['next_version'],'matches':len(rows),'wins':sum(r['outcome']=='win' for r in rows),
        'losses':sum(r['outcome']=='loss' for r in rows),'draws':sum(r['outcome']=='draw' for r in rows),'loss_streak':streak}
