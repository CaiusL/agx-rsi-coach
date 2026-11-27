"""Frozen local movement inference using own state and packaged public geometry.

Training and simulation stay outside the submission. The caller owns combat,
objectives, movement eligibility and the rule-controller fallback.
"""
import hashlib
import io
import json
import math
from pathlib import Path
from zipfile import BadZipFile

import numpy as np

MODEL_FILE = 'weights/fps_nav_ml.npz'
MANIFEST_FILE = 'weights/fps_nav_ml_manifest.npz'
FEATURE_CONTRACT = 'fps_engine_env_v3_43x25'
DECISION_TICKS = 3
ACTIONS = ((0,0,0,0,False,False),(1,0,0,0,False,False),(0,1,0,0,False,False),
 (0,-1,0,0,False,False),(0,0,1,0,False,False),(0,0,-1,0,False,False),
 (1,0,1,0,False,False),(1,0,-1,0,False,False),(1,0,.5,0,False,False),
 (1,0,-.5,0,False,False),(1,0,0,0,True,False),(1,0,0,0,False,True),
 (.707,.707,0,0,False,False),(.707,-.707,0,0,False,False),(-1,0,0,0,False,False),
 (0,0,0,0,True,False),(0,0,0,.5,False,False),(0,0,0,-.5,False,False),
 (1,0,0,.5,False,False),(1,0,0,-.5,False,False),(1,0,.5,0,False,True),
 (1,0,-.5,0,False,True),(.707,.707,0,0,True,False),(.707,-.707,0,0,True,False),
 (.35,0,0,0,False,False))
ANGLES = tuple(i*math.pi/4 for i in range(8))
FEATURES = ('goal_forward','goal_right','goal_up','goal_range','velocity_forward','velocity_right','velocity_up',
 'camera_sin','camera_cos','camera_pitch','grounded','crouch','max_speed','last_stall','last_progress')+tuple(
 f'public_ray_{height}_{i}' for height in ('knee','chest') for i in range(8))+tuple(
 f'floor_{kind}_{i}' for i in range(4) for kind in ('support','height'))+(
 'previous_forward','previous_right','previous_turn','jump_was_pressed')
SHAPES = {'w0':(43,64),'b0':(64,),'w1':(64,64),'b1':(64,),'w2':(64,25),'b2':(25,)}
# Public guide speeds, converted from inches/s to metres/s; no team inference.
SPEEDS = {'ak47':(215,215),'m4a1':(225,225),'awp':(200,100),
 'pistol':(240,240),'usp':(240,240),'elite':(240,240),'p250':(240,240),
 'fiveseven':(240,240),'deagle':(230,230),'nova':(220,220),'mag7':(225,225),
 'mp9':(240,240),'mp7':(220,220),'bizon':(240,240),'scar20':(215,120),
 'm4a4':(225,225),'ssg08':(230,230),'tec9':(240,240),'xm1014':(215,215),
 'sawedoff':(210,210),'mac10':(240,240),'galilar':(215,215),'sg553':(210,150)}


def weapon_speed(me, slot=None):
    """Return a supported public weapon speed, or None to use rule movement."""
    selected = me.get('active_slot') if slot is None else slot
    weapons = me.get('weapons') or []
    if type(selected) is not int or not 0 <= selected < len(weapons):
        return None
    weapon = weapons[selected]
    if not isinstance(weapon, dict) or weapon.get('id') not in SPEEDS:
        return None
    zoomed = bool(me.get('zoom_level')) and selected == me.get('active_slot')
    return SPEEDS[weapon['id']][int(zoomed)]*.0254


def decode(index):
    if type(index) is not int or not 0 <= index < len(ACTIONS):
        raise ValueError('Unknown ML movement action')
    forward,right,yaw,pitch,crouch,jump = ACTIONS[index]
    return {'move_forward':forward,'move_right':right,'yaw_rate':yaw,
            'pitch_rate':pitch,'crouch':crouch,'jump':jump}


def _own(me):
    required = ('x','y','z','vx','vy','vz','yaw','pitch')
    values = {key:float(me[key]) for key in required}
    if not all(math.isfinite(value) for value in values.values()):
        raise ValueError('Non-finite own movement state')
    if 'grounded' not in me or 'crouch' not in me:
        raise ValueError('Incomplete own movement state')
    values['grounded'],values['crouch'] = bool(me['grounded']),bool(me['crouch'])
    return values


def features(me, goal, speed, geometry, previous=0, stall=0, progress=0):
    """The exact 43 training features, using only public geometry ray queries."""
    state = _own(me);goal = np.asarray(goal,dtype=float)
    if goal.shape != (3,) or not np.isfinite(goal).all() or not math.isfinite(speed) or speed <= 0:
        raise ValueError('Invalid ML movement goal or speed')
    if type(previous) is not int or not 0 <= previous < len(ACTIONS):
        raise ValueError('Unknown previous ML action')
    if not math.isfinite(float(stall)) or not math.isfinite(float(progress)):
        raise ValueError('Invalid movement history')
    dx,dy,dz = goal-[state['x'],state['y'],state['z']]
    c,s = math.cos(state['yaw']),math.sin(state['yaw']);distance = max(.5,math.hypot(dx,dy))
    values = [(dx*c-dy*s)/distance,(dx*s+dy*c)/distance,dz/3,min(math.hypot(dx,dy)/10,2),
        (state['vx']*c-state['vy']*s)/7,(state['vx']*s+state['vy']*c)/7,state['vz']/8,
        s,c,state['pitch']/1.5,float(state['grounded']),float(state['crouch']),speed/7,
        float(stall),np.clip(progress,-1,1)]
    for height in (.35,1.3):
        origin = (state['x'],state['y'],state['z']+height)
        for offset in ANGLES:
            angle = state['yaw']+offset
            end = (state['x']+3*math.cos(angle),state['y']-3*math.sin(angle),origin[2])
            hit,t,_ = geometry.raycast(origin,end)
            values.append(float(t) if hit else 1.)
    for offset in ANGLES[::2]:
        angle = state['yaw']+offset;x = state['x']+.8*math.cos(angle);y = state['y']-.8*math.sin(angle)
        hit,_,point = geometry.raycast((x,y,state['z']+.6),(x,y,state['z']-2))
        values.extend((float(hit),np.clip((point[2]-state['z'])/2,-1,1) if hit else -1.))
    prior = ACTIONS[previous];values.extend((prior[0],prior[1],prior[2],float(prior[5])))
    result = np.asarray(values,dtype=np.float32)
    if result.shape != (43,) or not np.isfinite(result).all():
        raise ValueError('Non-finite public movement features')
    return result


def forward(model, x):
    """Same NumPy inference operations and float32 weights as training."""
    return np.tanh(np.tanh(x@model['w0']+model['b0'])@model['w1']+model['b1'])@model['w2']+model['b2']


def _manifest(path):
    """Numeric NPZ envelope admitted by the submission's asset contract."""
    content = path.read_bytes()
    if len(content)>128*1024:raise ValueError('Oversized ML manifest archive')
    with np.load(io.BytesIO(content),allow_pickle=False) as archive:
        if archive.files!=['json_utf8']:raise ValueError('Unexpected ML manifest fields')
        data = archive['json_utf8']
    if data.dtype!=np.dtype('uint8') or data.ndim!=1 or not 0<len(data)<=64*1024:
        raise ValueError('ML manifest requires a bounded uint8 vector')
    return json.loads(data.tobytes().decode('utf8'))


class NavML:
    def __init__(self, weights_dir, expected_sha256, geometry=None, *, manifest=None,
                 model_path=MODEL_FILE, max_burst_decisions=40, cooldown_ticks=60,
                 max_stalled_decisions=8):
        self.geometry,self.model,self.ready = geometry,None,False
        self.expected_sha256 = expected_sha256
        self.reason = None;self.inferences = self.proposals = self.fallbacks = self.applied = 0
        self.max_burst_decisions = max_burst_decisions;self.cooldown_ticks = cooldown_ticks
        self.max_stalled_decisions = max_stalled_decisions
        self._last_seen_tick = None;self._cooldown_until = 0;self._burst = 0
        self._clear_history()
        try:
            if (not isinstance(expected_sha256,str) or len(expected_sha256)!=64 or
                    any(c not in '0123456789abcdef' for c in expected_sha256)):
                raise ValueError('Pinned lowercase model SHA-256 required')
            if any(type(v) is not int or v <= 0 for v in
                   (max_burst_decisions,cooldown_ticks,max_stalled_decisions)):
                raise ValueError('Positive integer ML movement budgets required')
            root = Path(weights_dir);content = (root/model_path).read_bytes()
            if len(content)>1024*1024 or hashlib.sha256(content).hexdigest()!=expected_sha256:
                raise ValueError('Frozen ML model hash/size mismatch')
            meta = _manifest(root/MANIFEST_FILE) if manifest is None else manifest
            expected = {'schema':1,'model_sha256':expected_sha256,'features':43,'actions':25,
                        'hidden_units':[64,64],'feature_contract':FEATURE_CONTRACT}
            if any(meta.get(k)!=v for k,v in expected.items()):
                raise ValueError('Frozen ML manifest contract mismatch')
            if 'feature_names' in meta and meta['feature_names']!=list(FEATURES):
                raise ValueError('ML feature order mismatch')
            if 'action_space' in meta and meta['action_space']!=[list(a) for a in ACTIONS]:
                raise ValueError('ML action order mismatch')
            with np.load(io.BytesIO(content),allow_pickle=False) as archive:
                if set(archive.files)!=set(SHAPES):raise ValueError('Unexpected ML tensor fields')
                model = {key:archive[key].copy() for key in SHAPES}
            if any(v.shape!=SHAPES[k] or v.dtype!=np.dtype('float32') or not np.isfinite(v).all()
                   for k,v in model.items()):
                raise ValueError('Invalid ML tensor shape, dtype or values')
            for value in model.values():value.flags.writeable = False
            self.model,self.ready = model,True
        except (OSError,ValueError,KeyError,TypeError,AttributeError,BadZipFile) as exc:
            self.reason = type(exc).__name__+': '+str(exc)[:180]

    def _clear_history(self):
        self._target = None;self._origin = None;self._decision_tick = None
        self._record_tick = None;self._previous = 0;self._proposal = None
        self._blocked = 0;self._unproductive = 0;self._best = None

    def bind_geometry(self, geometry):
        if geometry is not self.geometry:
            self.geometry = geometry;self.suspend('map_changed')

    def suspend(self, reason='preempted'):
        """Discard action history whenever another behavior owns the controls."""
        self._clear_history();self._burst = 0
        if self.ready:self.reason = reason

    def _fallback(self, reason, tick=None):
        self.fallbacks += 1;self.suspend(reason)
        if tick is not None:self._cooldown_until = tick+self.cooldown_ticks
        return None

    def propose(self, me, waypoint, speed, match_tick):
        """Return a bounded travel proposal; None requests the rule fallback."""
        if not self.ready:return None
        try:
            if type(match_tick) is not int or match_tick < 0:raise ValueError('Invalid match tick')
            state = _own(me);target = tuple(map(float,waypoint))
            if len(target)!=3 or not all(math.isfinite(v) for v in target):raise ValueError('Invalid waypoint')
            if self._last_seen_tick is not None and match_tick < self._last_seen_tick:
                self._cooldown_until = 0;self.suspend('tick_reset')
            self._last_seen_tick = match_tick
            if match_tick < self._cooldown_until:
                self.reason = 'cooldown';return None
            if self.geometry is None or not self.geometry.ready:return self._fallback('public_geometry_unavailable')
            if me.get('movement_mode') in ('ladder','ladder_exit'):return self._fallback('unsupported_movement_mode')
            if self._decision_tick is not None and (self._record_tick is None or self._record_tick<self._decision_tick):
                return self._fallback('unacknowledged_movement')
            if (self._record_tick is not None and match_tick-self._record_tick>6):
                self._clear_history();self._burst = 0
            if self._target != target:
                self._clear_history();self._target = target
            if self._decision_tick is not None and match_tick-self._decision_tick<DECISION_TICKS:
                return dict(self._proposal) if self._proposal is not None else None
            position = [state['x'],state['y'],state['z']];progress = 0.;stall = 0
            if self._origin is not None:
                progress = math.dist(self._origin,target)-math.dist(position,target)
                moving = math.hypot(ACTIONS[self._previous][0],ACTIONS[self._previous][1])>.2
                stall = int(moving and math.dist(self._origin,position)<.005)
            self._blocked = self._blocked+1 if stall else 0
            distance = math.dist(position,target)
            if self._best is None or distance<self._best-.25:self._best = distance;self._unproductive = 0
            else:self._unproductive += 1
            if (self._burst>=self.max_burst_decisions or self._blocked>=self.max_stalled_decisions
                    or self._unproductive>=30):return self._fallback('movement_budget',match_tick)
            x = features(me,target,speed,self.geometry,self._previous,stall,progress)
            values = forward(self.model,x[None,:])[0]
            if values.shape!=(25,) or not np.isfinite(values).all():raise ValueError('Non-finite ML logits')
            index = int(np.argmax(values));proposal = decode(index)
            self._proposal = proposal;self._decision_tick = match_tick;self._origin = position
            self._burst += 1;self.inferences += 1;self.proposals += 1;self.reason = None
            return dict(proposal)
        except (ValueError,KeyError,TypeError,AttributeError,IndexError,RuntimeError) as exc:
            return self._fallback(type(exc).__name__+': '+str(exc)[:180])

    def record(self, me, final_action, match_tick, active=True):
        """Acknowledge actual returned movement; changed commands reset history."""
        if not active:
            self.suspend(self.reason or 'preempted');return
        try:
            _own(me)
            if self._proposal is None or type(match_tick) is not int:raise ValueError('No ML proposal to acknowledge')
            if any(final_action.get(key,False if key in ('crouch','jump') else 0)!=value
                   for key,value in self._proposal.items()):
                return self._fallback('movement_overridden')
            self._previous = ACTIONS.index(tuple(self._proposal[key] for key in
                ('move_forward','move_right','yaw_rate','pitch_rate','crouch','jump')))
            self._record_tick = match_tick;self.applied += 1
        except (ValueError,KeyError,TypeError,AttributeError) as exc:
            self._fallback(type(exc).__name__+': '+str(exc)[:180])

    def report(self):
        return {'ready':self.ready,'model_sha256':self.expected_sha256,'reason':self.reason,
                'inferences':self.inferences,'proposals':self.proposals,'applied_decisions':self.applied,
                'fallbacks':self.fallbacks,'burst_decisions':self._burst,'cooldown_until':self._cooldown_until}


TravelPolicy = NavML
