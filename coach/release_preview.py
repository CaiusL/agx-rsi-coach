"""Read-only previews of immutable submission archives."""
from functools import lru_cache
import hashlib
import io
import json
from pathlib import Path,PurePosixPath
import re
from urllib.parse import quote
import zipfile

from coach import release, sessions


def _identity(draft):
    from coach.loop import draft_id
    if not draft.get('strategy'):return None
    identity=draft_id(draft)
    return identity if draft.get('id') in (None,identity) else None


def _published(state,draft):
    identity=_identity(draft)
    slot='B' if state.get('phase')=='play_B' else 'A'
    return bool(identity and (draft.get('uploaded_id')==identity or
        (state.get(slot) or {}).get('live_hash')==identity))


def selection(state):
    session=state.get('session') or {};snapshot=session.get('release_snapshot') or {}
    replacement=state.get('draft') or {}
    replaced=bool(session.get('published_replacement_id') and
        session['published_replacement_id']==replacement.get('id') and _published(state,replacement))
    if snapshot and not replaced and not _published(state,snapshot):return snapshot,'frozen'
    for key,scope in (('draft','selected'),('next_draft','following_round')):
        candidate=state.get(key) or {}
        if candidate.get('ready') and not _published(state,candidate):return candidate,scope
    if replaced:return replacement,'published'
    return snapshot or state.get('draft') or {},'published' if snapshot or _published(state,state.get('draft') or {}) else 'selected'


def _inside(path):
    value=Path(path).resolve()
    if not value.is_relative_to(release.STORE.resolve()):raise ValueError('Release file is outside the release store')
    return value


def _verified(archive,manifest):
    archive=_inside(archive);manifest=_inside(manifest)
    if archive.parent!=manifest.parent:raise ValueError('Release manifest does not match archive')
    metadata=json.loads(manifest.read_text());blob=archive.read_bytes()
    if not isinstance(metadata,dict):raise ValueError('Invalid release manifest')
    digest=hashlib.sha256(blob).hexdigest()
    if digest!=metadata.get('bundle_sha256') or digest!=(metadata.get('files') or {}).get(archive.name):
        raise ValueError('Release archive checksum does not match its manifest')
    return metadata,blob


def _archived_locations(game, identity, digest):
    for manifest in release.STORE.glob(f'*/{game}-v*-{identity[:12]}/manifest.json'):
        try:
            metadata = json.loads(_inside(manifest).read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(metadata, dict):
            continue
        if (metadata.get('game'), metadata.get('draft_id'), metadata.get('bundle_sha256')) != (game, identity, digest):
            continue
        version = metadata.get('local_version')
        if type(version) is int and version > 0:
            yield manifest.parent/f'{game}-v{version}.zip', manifest, version


def _published_files(game, state, draft, identity):
    """Recover a rebuilt live selection from its recorded publication hash."""
    series = state.get('counted_series') or {}
    records = [*(series.get('releases') or []), *(state.get('release_identities') or [])]
    receipt = state.get('release_attempt') or {}
    if receipt.get('outcome') == 'complete':
        records.append(receipt)
    digests = {row['bundle_sha256'] for row in records if row.get('draft_id') == identity and row.get('bundle_sha256')}
    if len(digests) != 1:
        return {}
    digest = digests.pop()
    selected_version = draft.get('series_version')
    for archive, manifest, version in _archived_locations(game, identity, digest):
        if selected_version is None or selected_version == version:
            return {'archive':archive, 'manifest':manifest, 'draft_id':identity, 'bundle_sha256':digest}
    return {}


@lru_cache(maxsize=32)
def _listing(archive,manifest,signature):
    metadata,blob=_verified(archive,manifest)
    with zipfile.ZipFile(io.BytesIO(blob)) as package:
        members=[{'name':entry.filename,'bytes':entry.file_size} for entry in package.infolist() if not entry.is_dir()]
    return metadata,len(blob),members


def view(game,state):
    draft,scope=selection(state);identity=_identity(draft);session=state.get('session') or {}
    if not identity:return {'status':'empty','game':game,'message':'No selected submission yet.'}
    published=_published(state,draft)
    automatic = bool(session.get('enabled'))
    matches_remaining = sessions.matches_until_upload(state) if automatic and not published else 0
    scheduled = automatic and not published and not matches_remaining and scope != 'following_round' and session.get('status') != 'cadence_skipped'
    result={'game':game,'id':identity,'name':draft['strategy'].get('name'),'scope':scope,
        'version':draft.get('series_version') or draft.get('revision'),
        'status':'uploaded' if published else 'ready' if draft.get('ready') else 'held',
        'published':published,
        'upload_at':session.get('upload_at') if scheduled else None,
        'matches_until_upload': matches_remaining,
        'automatic':automatic,'frozen':scope=='frozen','files':[]}
    if result['status']=='held':
        return {**result,'message':'Waiting for a validated submission.'}
    info=draft.get('release_files') or {}
    try:
        if not info and published:
            info = _published_files(game, state, draft, identity)
        archive=_inside(info['archive']);manifest=_inside(info['manifest'])
        a,m=archive.stat(),manifest.stat()
        metadata,size,members=_listing(str(archive),str(manifest),(a.st_mtime_ns,a.st_size,m.st_mtime_ns,m.st_size))
        if (metadata.get('game')!=game or metadata.get('draft_id')!=identity or
                info.get('draft_id')!=identity or metadata.get('bundle_sha256')!=info.get('bundle_sha256') or
                (draft.get('series_version') is not None and metadata.get('local_version')!=draft['series_version'])):
            raise ValueError('Prepared files belong to a different submission')
        digest=metadata['bundle_sha256'];base=f'/api/submission-files/{game}/{identity}/{digest}/'
        result.update(version=metadata['local_version'],bundle_sha256=digest,
            archive={'name':archive.name,'bytes':size,'url':base+'bundle'},
            files=[{**item,'url':base+quote(item['name'],safe='/')} for item in members])
    except (KeyError,OSError,ValueError,TypeError,zipfile.BadZipFile):
        result.update(status='files_unavailable',message='The selected archive is not available for preview yet.')
    return result


def read_file(game,identity,digest,member):
    if (game not in ('fps','racing') or not re.fullmatch(r'[0-9a-f]{64}',identity) or
            not re.fullmatch(r'[0-9a-f]{64}',digest)):
        raise FileNotFoundError('Unknown submission')
    name=PurePosixPath(member)
    if (not re.fullmatch(r'[A-Za-z0-9_./-]+',member) or name.is_absolute() or
            any(part in ('.','..') for part in member.split('/')) or
            (member!='bundle' and name.suffix not in ('.py','.json','.npz'))):
        raise FileNotFoundError('Unknown release member')
    for archive, manifest, _ in _archived_locations(game, identity, digest):
        _,blob=_verified(archive,manifest)
        if member=='bundle':return blob,'application/zip',archive.name,True
        with zipfile.ZipFile(io.BytesIO(blob)) as package:
            try:body=package.read(member)
            except KeyError:raise FileNotFoundError('Unknown release member') from None
        kind='application/json; charset=utf-8' if name.suffix=='.json' else 'text/plain; charset=utf-8'
        if name.suffix=='.npz':kind='application/octet-stream'
        return body,kind,name.name,name.suffix=='.npz'
    raise FileNotFoundError('Unknown submission archive')
