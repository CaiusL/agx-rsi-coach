"""Published utility catalogue plus explicit local projectile/effect assumptions."""
from collections import Counter
import json
import math
from pathlib import Path

from coach.fps_training_geometry import Cover, expanded_inside, flash_exposure, smoke_blocks

CONTRACT=json.loads((Path(__file__).resolve().parents[2]/'fps/assets/training_contract.json').read_text())
THROW_KINDS=tuple(CONTRACT['throw_kinds'])
THROW_STATES=tuple(CONTRACT['throw_states'])
THROW_MODES=tuple(CONTRACT['throw_modes'])
REFERENCE_THROW_SPEEDS={'full':14.,'lob':8.,'drop':2.}
REFERENCE_GRAVITY=9.81


def reference_dynamics():
    """Make the local simulator's response assumptions inspectable by its planner."""
    return {'basis':'Local reference assumptions; AGX projectile physics are unverified.',
        'decision_seconds':.05,'yaw_radians_per_second':3.,'pitch_radians_per_second':2.,
        'horizontal_axes':'forward=(cos(yaw),-sin(yaw)); pitch increases upward',
        'release_height_m':1.45,'throw_speed_mps':dict(REFERENCE_THROW_SPEEDS),
        'upward_velocity_added_mps':2.,'gravity_mps2':REFERENCE_GRAVITY,
        'fuse_seconds':{k:v['fuse_ticks']/60 for k,v in CONTRACT['utilities'].items()},
        'flash_duration_reference':'4.5 * max(0, 1-distance/30) * max(0.08, cos(flash_bearing-camera_yaw)); zero through cover',
        'flash':'Cover occlusion, distance and camera facing are evaluated at detonation. Timers then latch. '
            'Turning takes time at the stated angular rate. Teammates expose coarse zones rather than exact live coordinates.',
        'smoke':'Detonation waits for rest, then blooms over 0.6s to a 4.5m bilateral visibility mask.',
        'planning':'Evaluate a release and effect separately. Public map geometry and legal own observations can ground '
            'a prototype; private case labels, enemy coordinates, control worlds and scenario clocks are unavailable to the policy.'}


class Utilities:
    """No effect for buying/priming alone; inventory and release are required."""
    def __init__(self,cover=None,ground=0.):
        self.cover=cover or Cover([]);self.ground=ground;self.primed=None;self.projectiles=[]
        self.smokes=[];self.flashes=[];self.receipts=[];self.counts=Counter();self.ready_at=0.

    def command(self,action,time,position,yaw,pitch,inventory,live=True,busy=False):
        kind=action.get('throw','none');state=action.get('throw_state','idle');mode=action.get('throw_mode','full')
        if kind not in THROW_KINDS or state not in THROW_STATES or mode not in THROW_MODES:
            raise ValueError('Invalid published throwable action')
        if state=='cancel':self.primed=None;return
        if state=='idle' or kind=='none':return
        reason=None
        if not live or busy or time<self.ready_at:reason='phase_or_weapon_busy'
        elif kind not in CONTRACT['utilities']:reason='unsupported_reference_utility'
        elif state=='prime' and inventory.get(kind,0)<=0:reason='not_owned'
        elif state=='release' and (not self.primed or self.primed['kind']!=kind):reason='not_primed'
        elif state=='release' and time<=self.primed['time']:reason='release_needs_later_decision'
        if reason:
            self.counts['rejected']+=1;self.receipts.append({'type':'throw_rejected','kind':kind,'reason':reason});return
        if state=='prime':
            if self.primed is None:self.primed={'kind':kind,'time':time}
            return
        if inventory.get(kind,0)<=0:
            self.primed=None;self.counts['rejected']+=1;return
        inventory[kind]-=1;self.primed=None;self.ready_at=time+.35
        speed=REFERENCE_THROW_SPEEDS[mode]
        p=[position[0],position[1],position[2]+1.45]
        velocity=[math.cos(yaw)*math.cos(pitch)*speed,-math.sin(yaw)*math.cos(pitch)*speed,math.sin(pitch)*speed+2.]
        fuse=CONTRACT['utilities'][kind]['fuse_ticks']/60
        self.projectiles.append({'kind':kind,'position':p,'velocity':velocity,'detonate_at':time+fuse,'settled':False})
        self.counts['released']+=1;self.counts[kind]+=1
        self.receipts.append({'type':'throw','kind':kind,'position':list(position)})

    def advance(self,time,dt=.05):
        retained=[]
        for row in self.projectiles:
            old=row['position'];velocity=row['velocity']
            if not row['settled']:
                velocity[2]-=REFERENCE_GRAVITY*dt
                new=[old[i]+velocity[i]*dt for i in range(3)]
                support=self.ground
                for polygon,z,_ in self.cover.candidates(new,new,.05):
                    if z[1]<=old[2]+.08 and expanded_inside(new,polygon,.05):support=max(support,z[1])
                landed=new[2]<=support+.05 and old[2]>=support-.05
                if landed:
                    new[2]=support+.05;velocity[2]=abs(velocity[2])*.25;velocity[0]*=.55;velocity[1]*=.55
                    if math.sqrt(sum(v*v for v in velocity))<.8:row['settled']=True
                if not self.cover.sweep(tuple(old),tuple(new),.05,.05):
                    # A wall reverses horizontal motion; gravity continues.
                    # Freezing all coordinates here stranded smoke in midair.
                    velocity[0]*=-.35;velocity[1]*=-.35
                    vertical=(old[0],old[1],new[2])
                    new=list(vertical) if self.cover.sweep(tuple(old),vertical,.05,.05) else list(old)
                row['position']=new
            if time<row['detonate_at'] or (row['kind']=='smokegrenade' and not row['settled']):
                retained.append(row);continue
            if row['kind']=='flashbang':
                self.flashes.append({'position':list(row['position']),'at':time})
            else:
                self.smokes.append({'position':list(row['position']),'at':time,'until':time+18.})
            self.counts['detonated']+=1
        self.projectiles=retained;self.smokes=[s for s in self.smokes if time<s['until']]

    def obscured(self,a,b,time):
        # Resting smoke blooms gradually and blocks both teams equally here.
        return any(smoke_blocks(a,b,s['position'],4.5*min(1.,max(0.,time-s['at'])/.6)) for s in self.smokes)

    def blindness(self,eye,yaw,time):
        remaining=0.
        for flash in self.flashes:
            exposure=flash_exposure(eye,yaw,flash['position'],self.cover)
            until=flash['at']+4.5*exposure
            if flash['at']<=time<until:remaining=max(remaining,until-time)
        return remaining

    def pending_blindness(self,eye,yaw,time):
        """Compute at detonation, then callers latch the resulting timer."""
        return max((4.5*flash_exposure(eye,yaw,f['position'],self.cover)
                    for f in self.flashes if abs(time-f['at'])<1e-8),default=0.)


def guidance(compact=False):
    if compact:
        return {'source_url':CONTRACT['source_url'],
            'fields':{'throw':['smokegrenade','flashbang'],'throw_state':THROW_STATES,'throw_mode':THROW_MODES},
            'workflow':'Optional threatened-entry experiment: preserve a usable gun/objective, check owned inventory and throw_ready, '
                'prime then release later and verify receipts/effect. Historical exact-map danger is only a prior. '
                'Smoke blocks both sides; flash needs cover/timing and self/team blind protection. '
                'Use current legal cues for re-peek direction. More throws or avoiding contact earns no gain.'}
    return {'rules_version':CONTRACT['rules_version'],'source_url':CONTRACT['source_url'],
        'reference_dynamics':reference_dynamics(),
        'legal_throw_fields':{'throw':THROW_KINDS,'throw_state':THROW_STATES,'throw_mode':THROW_MODES},
        'published_utilities':CONTRACT['utilities'],
        'instruction':'Smoke and flashes are optional entry experiments, not mandatory purchases. '
            'Use available inventory, cash, purchase window, throw_ready, weapon status and receipts. '
            'Prime and later release explicitly; a throw request is not a successful throw. '
            'Use exact-map historical danger only as a prior; current legal cues must justify the contact direction. '
            'Smoke can isolate a second angle but also blocks your own vision. Do not push through it blindly. '
            'Flash needs timing/cover and turn-away/re-peek checks; avoid self/team blindness and do not assume an enemy was blinded. '
            'Keep a usable gun and objective progress. More utility requests alone earn no improvement. '
            'Record actual releases, effective cover/protected entry, self-blind time and subsequent real contact outcomes.'}
