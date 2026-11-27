"""Install simulator updates without discarding compatible navigation learning."""
import fcntl
import hashlib
import json
from pathlib import Path
import shutil
import tarfile

import numpy as np
from coach import fps_engine_sim as sim, fps_engine_learning as learning, fps_engine_env as env, ml_data
from coach.public_match_data import save,sha

# Transitive simulator inputs used by the current movement-only training backend.
NAVIGATION_FILES=('fpssim/__init__.py','fpssim/common.py','fpssim/catalog.json','fpssim/movement.py',
                  'fpssim/meshmove.py','fpssim/collision.py','fpssim/geometry.py','fpssim/geometry_voxel.py','fpssim/trimesh.py')
TRAINING_FILES=('fps_engine_env.py','fps_engine_learning.py','fps_engine_maps.py','fps_engine_sim.py','kit_policy.py')


def navigation_files(root):return {name:sha(Path(root)/name) for name in NAVIGATION_FILES}


def _resume_checkpoint(previous_archive,new_archive,unchanged):
    folder=learning.folder();path=folder/'report.json'
    if not path.exists() or not unchanged:return {'preserved':False,'reason':'No compatible navigation checkpoint'}
    report=json.loads(path.read_text())
    source=b''.join(Path(learning.__file__).with_name(name).read_bytes() for name in TRAINING_FILES)
    if report.get('environment_source_sha256')!=hashlib.sha256(source).hexdigest():
        return {'preserved':False,'reason':'Training source changed; normal checkpoint validation will decide reuse'}
    for kind in ('model','dataset'):
        if sha(folder/(kind+'.npz'))!=report.get(kind+'_sha256'):raise ValueError('Checkpoint integrity mismatch before simulator upgrade')
    worlds=env.maps();seed=419;weights=report['map_weights']
    def identity(archive):
        return hashlib.sha256(source+json.dumps([learning.SCHEMA,seed,weights,archive,
            [(w.name,w.identity) for w in worlds]],sort_keys=True).encode()).hexdigest()
    if report.get('world_identity')!=identity(previous_archive):
        return {'preserved':False,'reason':'Map, seed or checkpoint identity changed; no compatibility claim made'}
    if report.get('feature_names')!=list(env.FEATURES) or report.get('network',{}).get('actions')!=[list(a) for a in env.ACTIONS]:
        raise ValueError('Navigation schema changed before compatible upgrade')
    with np.load(folder/'dataset.npz',allow_pickle=False) as archive:data={k:archive[k].copy() for k in env.KEYS}
    learning._validate_data(data,worlds)
    backup=folder/'upgrade-backup';backup.mkdir(exist_ok=True)
    for name in ('model.npz','dataset.npz','report.json'):shutil.copy2(folder/name,backup/name)
    migration={'previous_archive_sha256':previous_archive,'runtime_archive_sha256':new_archive,
               'previous_world_identity':report['world_identity'],'resume_world_identity':identity(new_archive),
               'navigation_files_unchanged':True,'model_sha256':report['model_sha256'],
               'dataset_sha256':report['dataset_sha256'],'generation':report['generation']}
    report.update(world_identity=identity(new_archive),runtime_engine_archive_sha256=new_archive,
                  compatible_engine_update=migration)
    # engine_archive_sha256/trained_at continue identifying the actual last batch.
    save(path,report)
    return {'preserved':True,'generation':report['generation'],'buffer_transitions':len(data['x']),'migration':migration}


def install(path):
    """Wait-free locking avoids swapping source underneath a training batch."""
    ml_data.STORE.mkdir(parents=True,exist_ok=True)
    with (ml_data.STORE/'train.lock').open('a') as training_lock,(ml_data.STORE/'engine_train.lock').open('a') as engine_lock:
        for handle in (training_lock,engine_lock):
            try:fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise RuntimeError('A training batch is active; retry simulator installation after it completes')
        previous_archive=sim.manifest();before=navigation_files(sim.ENGINE);incoming={}
        with tarfile.open(path,'r:gz') as archive:
            for name in NAVIGATION_FILES:
                file=archive.extractfile('fpssim-release/'+name)
                if file is None:raise ValueError('Updated archive is missing '+name)
                incoming[name]=hashlib.sha256(file.read()).hexdigest()
        backups=set(sim.ENGINE.parent.glob(sim.ENGINE.name+'.previous-*'))
        result=sim.install_archive(path)
        new_backups=set(sim.ENGINE.parent.glob(sim.ENGINE.name+'.previous-*'))-backups
        previous_folder=next(iter(new_backups)) if len(new_backups)==1 else None
        try:
            after=navigation_files(sim.ENGINE)
            if after!=incoming:raise ValueError('Installed simulator does not match the supplied archive')
            checkpoint=_resume_checkpoint(previous_archive,result['engine_archive_sha256'],before==after)
        except Exception:
            if previous_folder:
                failed=sim.ENGINE.with_name(sim.ENGINE.name+'.failed-update')
                if failed.exists():shutil.rmtree(failed)
                sim.ENGINE.rename(failed);previous_folder.rename(sim.ENGINE)
            raise
        result.update(previous_archive_sha256=previous_archive,navigation_compatible=before==after,
                      navigation_file_sha256=after,checkpoint=checkpoint,previous_installation=str(previous_folder))
        save(sim.ENGINE.parent/'last-upgrade.json',result)
        return result
