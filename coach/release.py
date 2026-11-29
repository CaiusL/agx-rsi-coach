"""Immutable, reproducible local release files; preparing them never uploads."""
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import zipfile
import io
from coach.config import ROOT
from coach.bundle import build
from coach import series

STORE=ROOT/'state/releases'


def register_published_racing(state, draft, bundle_sha256):
    """Register the exact confirmed racing bundle for later played-version lookup."""
    reviewed = {**draft, 'ready': True}
    series.stamp(state, reviewed)
    blob = build('racing', reviewed['strategy'], reviewed.get('code'))
    if hashlib.sha256(blob).hexdigest() != bundle_sha256:
        raise ValueError('The local archive differs from the confirmed AGX bundle')
    registered = prepare('racing', state, reviewed)
    if registered['bundle_sha256'] != bundle_sha256:
        raise ValueError('The registered archive differs from the confirmed AGX bundle')
    return registered


def prepare(game,state,draft,*,archive=None):
    from coach.loop import draft_id
    if not draft.get('ready'):raise ValueError('Only validated drafts can be packaged')
    if draft_id(draft)!=draft.get('id'):raise ValueError('Draft source/book changed; validate a fresh snapshot before packaging')
    series.stamp(state,draft)
    epoch=(state.get('counted_series') or {}).get('id','local')
    number=draft.get('series_version') or draft.get('revision') or 1
    identity=draft['id'];prefix=f'{game}-v{number}'
    if game=='fps':
        from coach import fps_plan_workflow
    if game=='fps' and fps_plan_workflow.is_plan(draft):
        blob,_=fps_plan_workflow.scope(draft,archive)
    elif game == 'racing' and archive is not None:
        blob = archive
    else:
        blob=build(game,draft['strategy'],draft.get('code'))
    folder=STORE/epoch/f'{prefix}-{identity[:12]}';folder.mkdir(parents=True,exist_ok=True)
    archive=folder/f'{prefix}.zip'
    if archive.exists() and archive.read_bytes()!=blob:
        raise ValueError('Reviewed archive already exists with different bytes; use a new validated snapshot')
    archive.write_bytes(blob)
    files={}
    with zipfile.ZipFile(io.BytesIO(blob)) as bundle:
        sources = ('agent.py', 'strategy.py')
        if game == 'racing':
            sources += ('formula_driver.py',)
            if 'formula_pace.py' in bundle.namelist():
                sources += ('formula_pace.py',)
        for name in sources:
            data=bundle.read(name);target=folder/f'{prefix}-{name}'
            if target.exists() and target.read_bytes()!=data:raise ValueError('Reviewed source file changed; inspect before rebuilding')
            target.write_bytes(data)
            files[target.name]=hashlib.sha256(data).hexdigest()
    files[archive.name]=hashlib.sha256(blob).hexdigest()
    racing_source = None
    if game == 'racing':
        from coach.racing_profiles import profiles
        from coach.racing_driver import is_snapshot
        if profiles(draft.get('code')) or f'{prefix}-formula_pace.py' in files or is_snapshot(draft.get('code')):
            # Preserve editable overrides and the unified driver alongside
            # their packaged assets and separate modules.
            racing_source = draft['code']
    metadata={'prepared_at':datetime.now(timezone.utc).isoformat(),'game':game,'series_id':epoch,
        'author':draft.get('author','omlx'),'reserved_round':(state.get('round_authority') or {}).get('round_at'),
        'local_version':number,'build_revision':draft.get('revision'),'draft_id':identity,
        'name':draft['strategy'].get('name'),'validation_stage':draft.get('validation_stage'),
        'validation_status':(draft.get('behavior_assessment') or {}).get('status'),
        'admission_policy':draft.get('admission_policy'),
        'performance_verified':bool(draft.get('match_validated',False)),
        'report_sha256':hashlib.sha256((draft.get('report') or '').encode()).hexdigest(),
        'bundle_sha256':files[archive.name],'files':files,
        **({'racing_source': racing_source} if racing_source else {}),
        **({'fps_plan':draft['fps_plan']} if game=='fps' and 'fps_plan' in draft else {}),
        'note':'Local file numbering is separate from AGX-assigned version IDs. Preparing this archive does not submit it.'}
    manifest=folder/'manifest.json';manifest.write_text(json.dumps(metadata,ensure_ascii=False,indent=2)+'\n')
    return {'draft_id':identity,'bundle_sha256':metadata['bundle_sha256'],'archive':str(archive),
        'manifest':str(manifest),'local_version':number,'prepared_at':metadata['prepared_at']}
