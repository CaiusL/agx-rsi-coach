"""Retain public map geometry independently of per-match raw export retention."""
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import tempfile
import uuid

from coach import fps_engine_sim
from coach.public_match_data import rows,save,sha


def fingerprint(m):
    return hashlib.sha256(json.dumps(m,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def store_map(m,mid,static_sha,store=None):
    folder=Path(store or fps_engine_sim.DATA/'maps')
    known={json.loads(p.read_text())['map_id'] for p in
           (fps_engine_sim.ROOT/'fps/agx-fps-kit/data').glob('fps-*.mapdata.json')}
    if m.get('id') not in known:raise ValueError('Unknown public map version')
    uuid.UUID(mid)
    if not m.get('nav',{}).get('nodes'):raise ValueError('Public navigation hints required')
    result={'schema':1,'map':m,'map_sha256':fingerprint(m),'source_match_id':mid,
            'public_static_sha256':static_sha,'retained_at':datetime.now(timezone.utc).isoformat(),
            'source':'AGX public static scene; map geometry only, no observations/actions/players'}
    save(folder/(m['id']+'.json'),result);return result


def capture(focus):
    m,_,_=fps_engine_sim.reference(focus)
    return store_map(m,focus['match_id'],focus['public_analysis']['source_files']['static']['sha256'])


def collect(client,references,store=None):
    """Download each map once; remove temporary match exports after extraction."""
    results=[]
    for identifier,history in references.items():
        if not history:continue
        ref=history[0];mid=str(uuid.UUID(ref['match_id']));expected=(ref.get('source_hashes') or {}).get('static')
        if not expected:raise ValueError('Verified source checksum required for '+identifier)
        with tempfile.TemporaryDirectory(prefix='fps-map-source-') as folder:
            path=Path(folder)/'static.download'
            status,_=client.download(f'/api/v1/python-submissions/recordings/{mid}/static',{},path)
            if status!=200 or sha(path)!=expected:raise ValueError('Public static checksum mismatch: '+identifier)
            m=next((r['map'] for r in rows(path) if isinstance(r.get('map'),dict)),None)
            if not m or m.get('id')!=identifier:raise ValueError('Public map ID mismatch: '+identifier)
            row=store_map(m,mid,expected,store)
            results.append({'map_id':identifier,'map_sha256':row['map_sha256']})
    return results


def maps(store=None):
    result=[]
    for path in sorted(Path(store or fps_engine_sim.DATA/'maps').glob('*.json')):
        row=json.loads(path.read_text());m=row['map']
        if row.get('schema')!=1 or row.get('map_sha256')!=fingerprint(m):
            raise ValueError('Retained public map checksum mismatch: '+path.name)
        result.append(row)
    return result
