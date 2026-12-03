"""Deterministic local match fixture for a candidate FPS agent.

This is an approximation of the engine, not the engine. It exists so a rewrite
can be rejected before it spends an upload. Run as a script:

    python3 -I coach/gate_fps.py <candidate_dir> [--package exact.zip]

It prints one JSON object. The candidate directory holds agent.py and strategy.py.
"""

from __future__ import annotations

import argparse
import importlib.util
import functools
import types
import json
import math
import os
import sys
import traceback
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from fps_geometry import aim_errors
from fps_tactics import tactical_regressions
from fps_objectives import objective_regressions

DT = 0.05
SPEED = 5.0
TURN = 3.0
PITCH_TURN = 2.0
FREEZE_TICKS = 120
BUY_WINDOW_TICKS = 500
LIVE_TICKS = 2300
PLANT_TICKS = 60
DEFUSE_TICKS = 200
KIT_TICKS = 100
RELOAD_TICKS = 40
WALL = (3.0, 3.0, 15.0, 15.0)
BOUNDS = 30.0
RECOIL_YAW = 0.003
RECOIL_PITCH = 0.008

ACTION_KEYS = {
    "weapon_slot", "buy", "yaw_rate", "pitch_rate", "fire", "reload",
    "move_forward", "move_right", "jump", "use", "ladder", "crouch",
    "walk", "throw", "throw_state", "throw_mode", "zoom_level",
}

PRICES = {
    "armor": 650, "helmet": 1000, "defusekit": 400, "decoy": 50,
    "flashbang": 200, "smokegrenade": 300, "molotov": 400, "incgrenade": 500,
    "hegrenade": 300,
    "ak47": 2700, "m4a1": 2900, "m4a4": 2900, "awp": 4750, "scar20": 5000, "galilar": 1800, "mac10": 1050,
    "mp9": 1250, "tec9": 500, "fiveseven": 500,
}


def action_error(action):
    if not isinstance(action,dict):return 'act must return a dict'
    for key,value in action.items():
        if key not in ACTION_KEYS:return f'unknown action field {key}'
        if key in ('yaw_rate','pitch_rate','move_forward','move_right'):
            if type(value) not in (int,float) or not math.isfinite(value) or not -1<=value<=1:
                return f'{key} must be finite numeric [-1,1]'
        elif key in ('fire','reload','jump','crouch','walk') and type(value) is not bool:return f'{key} must be bool'
        elif key=='weapon_slot' and (type(value) is not int or value not in (0,1,2)):return 'weapon_slot must be integer 0, 1 or 2'
        elif key=='zoom_level' and (type(value) is not int or value not in (0,1,2)):return 'zoom_level must be integer 0, 1 or 2'
        elif key=='throw' and (type(value) is not str or value not in ('none','hegrenade','flashbang','smokegrenade','molotov','incgrenade','decoy')):return 'invalid throwable kind'
        elif key=='throw_state' and (type(value) is not str or value not in ('idle','prime','release','cancel')):return 'invalid throw state'
        elif key=='throw_mode' and (type(value) is not str or value not in ('full','lob','drop')):return 'invalid throw mode'
        elif key=='buy' and (type(value) is not str or value not in {*PRICES,'none'}):return 'invalid buy item'
        elif key=='use' and (type(value) is not str or value not in ('none','plant','defuse')):return 'invalid use action'
        elif key=='ladder' and (type(value) is not str or value not in ('none','attach')):return 'invalid ladder action'
    return None


def clip(value, low, high):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return low
    if number != number:
        return low
    return max(low, min(high, number))


def in_wall(x, y):
    return WALL[0] <= x <= WALL[2] and WALL[1] <= y <= WALL[3]


def build_map():
    nodes = []
    index = {}
    for ix in range(-4, 5):
        for iy in range(-4, 5):
            x, y = ix * 6.0, iy * 6.0
            if in_wall(x, y):
                continue
            index[(ix, iy)] = len(nodes)
            nodes.append({"id": len(nodes), "position": [x, y, 0.0]})
    edges = []
    for (ix, iy), source in index.items():
        for dx, dy in ((1, 0), (0, 1)):
            target = index.get((ix + dx, iy + dy))
            if target is not None:
                edges.append({"from": source, "to": target, "kind": "walk"})
                edges.append({"from": target, "to": source, "kind": "walk"})
    return {
        "name": "gate_fixture",
        "nav": {"nodes": nodes, "edges": edges},
        "sites": [
            {"id": "A", "center": [24.0, 24.0, 0.0], "radius": 4.0},
            {"id": "B", "center": [-24.0, 24.0, 0.0], "radius": 4.0},
        ],
        "spawns": {"attack": [0.0, -24.0, 0.0], "defend": [0.0, -24.0, 0.0]},
    }


MAP = build_map()
SITES = {site["id"]: site for site in MAP["sites"]}
SEEN_KEYS = set()


class Seat:
    def __init__(self, side, cash, weapons, kit=False, carrying=False):
        self.side = side
        self.x, self.y = MAP["spawns"][side][:2]
        self.yaw = math.pi / 2
        self.pitch = 0.0
        self.vx = self.vy = 0.0
        self.cash = cash
        self.armor = 0
        self.helmet = False
        self.zoom_level = 0
        self.kit = kit
        self.weapons = weapons
        self.active_slot = 0 if weapons and weapons[0] else 1
        self.carrying = carrying
        self.reload_left = 0
        self.goal = None
        self.plant_ticks = 0
        self.defuse_ticks = 0
        self.travel = 0.0
        self.idle = 0
        self.move_ticks = 0
        self.toward_ticks = 0
        self.plant_outside = 0
        self.plant_outside_still = 0
        self.shots = 0
        self.hits = 0
        self.reloads = 0
        self.bought = []
        self.keys = set()
        self.hist = {}
        self.empty = 0
        self.peek_out = 0
        self.peek_switches = 0
        self._last_strafe = 0.0
        self.closest = {name: 1e9 for name in SITES}
        self.tick = 0
        self.crouch = False

    def primary(self):
        for weapon in self.weapons:
            if isinstance(weapon, dict) and weapon.get("id") not in (None, "knife", "pistol"):
                return weapon
        return None

    def ammo(self):
        weapon = self.active_weapon()
        return int(weapon.get("ammo") or 0) if weapon else 0

    def active_weapon(self):
        return self.weapons[self.active_slot] if 0 <= self.active_slot < len(self.weapons) else None

    def observation(self, tick, phase, bomb, enemy, mates):
        self.tick = tick * 3
        seen = None
        if enemy:
            seen = [{key: enemy[key] for key in ("seat", "x", "y", "z", "yaw", "alive", "crouch", "parts") if key in enemy}]
        primary = self.primary()
        return {
            "phase": phase,
            "round_index": 0,
            "round_tick": tick * 3,
            "match_tick": tick * 3,
            "buy_deadline_tick": (FREEZE_TICKS + BUY_WINDOW_TICKS) * 3,
            "side": self.side,
            "seat": 0,
            "map": MAP,
            "me": {
                "alive": True, "x": self.x, "y": self.y, "z": 0.0,
                "yaw": self.yaw, "pitch": self.pitch, "vx": self.vx, "vy": self.vy,
                "crouch": self.crouch, "grounded": True,
                "cash": self.cash, "armor": self.armor, "helmet": self.helmet,
                "zoom_level": self.zoom_level,
                "has_kit": self.kit, "weapons": self.weapons,
                "active_slot": self.active_slot,
                "slots": {"primary": primary["id"] if primary else None, "secondary": "pistol", "knife": "knife"},
                "ammo": self.ammo(), "throwable_kinds": ["flashbang"],
                "carrying_bomb": self.carrying, "ladder_id": None,
            },
            "visible": seen,
            "teammates": [{key: mate[key] for key in ("seat", "x", "y", "z", "alive") if key in mate} for mate in mates],
            "bomb": bomb,
        }

    def apply(self, action, bomb, enemy):
        invalid=action_error(action)
        if invalid:raise ValueError(invalid)
        self.crouch = action.get('crouch', self.crouch)
        slot=action.get('weapon_slot')
        if type(slot) is int and 0 <= slot < len(self.weapons) and self.weapons[slot]:self.active_slot=slot
        SEEN_KEYS.update(action.keys())
        self.keys.update(action.keys())
        for key, value in action.items():
            if key in ("use", "buy", "ladder"):
                label = f"{key}={value}"
            elif value:
                label = key
            else:
                continue
            self.hist[label] = self.hist.get(label, 0) + 1
        moving = clip(action.get("move_forward", 0), -1, 1) or clip(action.get("move_right", 0), -1, 1)
        acting = action.get("fire") or action.get("use") or action.get("reload") or action.get("buy")
        if not moving and not acting:
            self.idle += 1
        if not action:
            self.empty += 1

        item = action.get("buy")
        price = 350 if item == "helmet" and self.armor >= 100 else PRICES.get(item)
        if price is not None and self.cash >= price and item not in self.bought:
            self.cash -= price
            self.bought.append(item)
            if item == "armor":
                self.armor = 100
            elif item == "helmet":
                self.armor, self.helmet = 100, True
            elif item == "defusekit":
                self.kit = True
            elif item in ("ak47", "m4a1", "m4a4", "awp", "scar20", "galilar", "mac10", "mp9"):
                ammo = {"awp": 5, "scar20": 20}.get(item, 30)
                self.weapons[0] = {"id": item, "ammo": ammo, "recoil_yaw": RECOIL_YAW, "recoil_pitch": RECOIL_PITCH}
                self.active_slot=0

        weapon = self.active_weapon() or {}
        self.zoom_level = action.get("zoom_level", 0) if weapon.get("id") in ("awp", "scar20") else 0

        self.yaw += clip(action.get("yaw_rate", 0), -1, 1) * TURN * DT
        self.pitch = clip(self.pitch + clip(action.get("pitch_rate", 0), -1, 1) * PITCH_TURN * DT, -1.2, 1.2)
        forward = clip(action.get("move_forward", 0), -1, 1) * SPEED * DT
        right = clip(action.get("move_right", 0), -1, 1) * SPEED * DT
        strafe = clip(action.get("move_right", 0), -1, 1)
        if strafe and not forward:
            self.peek_out += 1
            if self._last_strafe and strafe * self._last_strafe < 0:
                self.peek_switches += 1
            self._last_strafe = strafe
        elif forward:
            self._last_strafe = 0.0
        if forward or right:
            self.move_ticks += 1
        dx = math.cos(self.yaw) * forward + math.sin(self.yaw) * right
        dy = -math.sin(self.yaw) * forward + math.cos(self.yaw) * right
        if self.goal and (dx or dy):
            if dx * (self.goal[0] - self.x) + dy * (self.goal[1] - self.y) > 0:
                self.toward_ticks += 1
        nx, ny = self.x + dx, self.y + dy
        if in_wall(nx, ny) or abs(nx) > BOUNDS or abs(ny) > BOUNDS:
            self.vx = self.vy = 0.0
        else:
            self.travel += math.hypot(nx - self.x, ny - self.y)
            self.x, self.y = nx, ny
            self.vx, self.vy = dx / DT, dy / DT
        for name, site in SITES.items():
            self.closest[name] = min(self.closest[name], math.hypot(self.x - site["center"][0], self.y - site["center"][1]))

        if self.reload_left:
            self.reload_left -= 1
            if self.reload_left == 0:
                weapon = self.active_weapon()
                if weapon:
                    weapon["ammo"] = 30
        elif action.get("reload") and self.ammo() < 30:
            self.reload_left = RELOAD_TICKS
            self.reloads += 1

        weapon = self.active_weapon() or {}
        punch = weapon.setdefault('aim_punch', {'yaw': 0., 'pitch': 0.})
        punch['yaw'] *= .65
        punch['pitch'] *= .65
        trigger = weapon.setdefault('trigger_state', {})
        pressed = bool(action.get('fire'))
        # Own exported USP observations show ready held-trigger requests consume
        # no ammo; the published baseline also pulses pistol/USP fire.
        trigger_ready = weapon.get('id') not in ('pistol','usp') or not trigger.get('pressed')
        trigger['pressed'] = pressed
        if pressed and trigger_ready and self.ammo() > 0 and self.reload_left == 0 and weapon.get('shot_ready', 0) <= self.tick:
            weapon = self.active_weapon()
            weapon["ammo"] = int(weapon["ammo"]) - 1
            self.shots += 1
            weapon['shots'] = weapon.get('shots', 0) + 1
            weapon['shot_ready'] = self.tick + (11 if weapon.get('id') in ('pistol','usp') else 6)
            if enemy:
                me = {'x': self.x, 'y': self.y, 'z': 0., 'crouch': self.crouch}
                errors = aim_errors(me, [enemy], self.yaw + 2*punch['yaw'], self.pitch + 2*punch['pitch'])
                if any(error <= tolerance for error, _, tolerance, _ in errors):
                    self.hits += 1
                    enemy["hp"] = max(0, enemy.get("hp", 100) - 27)
            punch['yaw'] += weapon.get('recoil_yaw', RECOIL_YAW)
            punch['pitch'] += weapon.get('recoil_pitch', RECOIL_PITCH)
        self.tick += 3

        use = action.get("use")
        if use == "plant" and not self.site_here():
            self.plant_outside += 1
            if not forward and not right:
                self.plant_outside_still += 1
        if use == "plant" and self.carrying and bomb["state"] in ("carried", "dropped"):
            here = self.site_here()
            if here and math.hypot(self.vx, self.vy) < 0.5:
                self.plant_ticks += 1
                if self.plant_ticks >= PLANT_TICKS:
                    bomb["state"] = "planted"
                    bomb["position"] = [self.x, self.y, 0.0]
                    self.carrying = False
            else:
                self.plant_ticks = 0
        else:
            self.plant_ticks = 0
        if use == "defuse" and bomb["state"] == "planted":
            spot = bomb.get("position") or [0, 0, 0]
            if math.hypot(spot[0] - self.x, spot[1] - self.y) <= 2.8 and math.hypot(self.vx, self.vy) < 0.5:
                self.defuse_ticks += 1
                if self.defuse_ticks >= (KIT_TICKS if self.kit else DEFUSE_TICKS):
                    bomb["state"] = "defused"
            else:
                self.defuse_ticks = 0
        else:
            self.defuse_ticks = 0

    def site_here(self):
        for name, site in SITES.items():
            if math.hypot(self.x - site["center"][0], self.y - site["center"][1]) <= site["radius"]:
                return name
        return None


def rifle(ammo=30):
    return [
        {"id": "ak47", "ammo": ammo, "recoil_yaw": RECOIL_YAW, "recoil_pitch": RECOIL_PITCH},
        {"id": "pistol", "ammo": 12, "recoil_yaw": RECOIL_YAW * 0.5, "recoil_pitch": RECOIL_PITCH * 0.5},
        {"id": "knife"},
    ]


def load_agent(folder: Path):
    sys.path.insert(0, str(folder))
    for name in ("strategy", "agent", "nav_geometry", "nav_budget", "nav_ml"):
        sys.modules.pop(name, None)
    spec = importlib.util.spec_from_file_location("candidate_agent", folder / "agent.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monitor_empty_errors(module)
    return module


def monitor_empty_errors(module):
    """Observe helper exceptions swallowed into empty live actions; do not alter behavior."""
    original_act = module.act
    pending = []
    module._gate_empty_errors = []
    for name, function in list(vars(module).items()):
        if name == "act" or not isinstance(function, types.FunctionType) or function.__globals__ is not vars(module):
            continue
        def observed(*args, _function=function, **kwargs):
            try:
                return _function(*args, **kwargs)
            except Exception as exc:
                frame = traceback.extract_tb(exc.__traceback__)[-1]
                pending.append(f"function={frame.name} line={frame.lineno} {type(exc).__name__}: {exc}")
                raise
        setattr(module, name, functools.wraps(function)(observed))
    def act(observation):
        pending.clear()
        action = original_act(observation)
        if (not action and pending and observation.get("phase") == "live"
                and (observation.get("me") or {}).get("alive", True)):
            module._gate_empty_errors.append(tuple(dict.fromkeys(pending)))
        return action
    module.act = act


def run_round(agent, seat, bomb, enemy=None, ticks=FREEZE_TICKS + LIVE_TICKS, goal=None, seat_id=0):
    agent.init({"contract_id": "rsi-fps-5.5", "seat": seat_id, "role": 0, "seed": 1, "weights_dir": "."})
    seat.goal = goal
    mates = [{"seat": 1, "alive": True, "x": seat.x + 2, "y": seat.y, "zone": "mid"}]
    for tick in range(ticks):
        phase = "buy" if tick < FREEZE_TICKS else "live"
        if enemy is not None and enemy.get("hp", 100) <= 0:
            enemy = None
        observation = seat.observation(tick, phase, bomb, enemy, mates)
        observation["seat"] = seat_id
        action = agent.act(observation)
        if not isinstance(action, dict):
            raise TypeError(f"act returned {type(action).__name__}, expected dict")
        if (phase == "buy" and enemy is None and not action.get("use")
                and (action.get("move_forward") or action.get("move_right"))):
            seat.early_moves = getattr(seat, "early_moves", 0) + 1
        seat.apply(action, bomb, enemy)
        if bomb["state"] == "defused" or seat.plant_ticks >= PLANT_TICKS:
            return tick
    return ticks


def trigger_cycle(agent, record):
    """Held semi-auto fire is not multiple shots. Exercise an actual trigger cycle."""
    agent.init({'contract_id':'rsi-fps-5.5','seat':0,'role':0,'seed':1,'weights_dir':'.'})
    seat=Seat('attack',0,[None,{'id':'usp','ammo':20},{'id':'knife'}])
    seat.x=seat.y=seat.yaw=0.
    enemy={'seat':9,'x':8.,'y':0.,'z':0.,'hp':10000,'alive':True}
    bomb={'state':'dropped','position':[0.,-24.,0.]}
    for tick in range(2000,2200):
        action=agent.act(seat.observation(tick,'live',bomb,enemy,[]))
        if not isinstance(action,dict):raise TypeError('Invalid trigger-cycle action')
        seat.apply(action,bomb,enemy)
    record('pistol_trigger_cycle',seat.shots>=3,
           f'{seat.shots} actual USP shots in 10s; holding fire without release fires once. Must cycle the trigger, not merely request fire.')


def engagement_matrix(agent, record):
    """Response checks on clear corridors and an immobilized, visible-target case."""
    for label,weapon,distance,height,blocked in (
        ('pistol_close','pistol',8.,0.,False),('rifle_long','ak47',45.,0.,False),
        ('rifle_elevated','ak47',25.,2.4,False),('rifle_blocked','ak47',45.,0.,True)):
        weapons=[{'id':weapon,'ammo':30},None,{'id':'knife'}] if weapon!='pistol' else [None,{'id':'pistol','ammo':20},{'id':'knife'}]
        seat=Seat('attack',0,weapons);seat.yaw=0.;seat.pitch=0.
        enemy={'seat':9,'alive':True,'x':seat.x+distance,'y':seat.y,'z':height,'hp':100,'parts':['head']}
        bomb={'state':'carried','position':[seat.x,seat.y,0.],'carrier_seat':1}
        agent.init({'contract_id':'rsi-fps-5.5','seat':0,'role':0,'seed':1,'weights_dir':'.'})
        initial=(seat.x,seat.y);responses=0
        originals={};calls={};selected=0;first_fight=None
        for name in ('fight','nearest_enemy','steer_to'):
            original=getattr(agent,name,None)
            if not callable(original):continue
            originals[name]=original
            def observed(*args,_name=name,_original=original,**kwargs):
                nonlocal selected,first_fight
                calls[_name]=calls.get(_name,0)+1
                result=_original(*args,**kwargs)
                if _name=='nearest_enemy' and result is not None:selected+=1
                if _name=='fight' and first_fight is None and len(args)>=2:
                    me,target=args[:2]
                    first_fight={'ammo':me.get('ammo'),'distance_m':round(math.hypot(target['x']-me['x'],target['y']-me['y']),1),
                                 'action':{k:result.get(k) for k in ('fire','move_forward','move_right','yaw_rate')} if isinstance(result,dict) else str(type(result))}
                return result
            setattr(agent,name,observed)
        try:
            for step in range(200):
                obs=seat.observation(1000+step,'live',bomb,enemy,[]);obs['seat']=0;obs['buy_deadline_tick']=0
                action=agent.act(obs)
                if not isinstance(action,dict):raise TypeError('Engagement returned non-dict')
                responses+=bool(action.get('fire') or action.get('jump') or abs(action.get('move_right') or 0)>.25 or (action.get('move_forward') or 0)<-.25)
                seat.apply(action,bomb,enemy)
                if blocked:seat.x,seat.y=initial;seat.vx=seat.vy=0.
        finally:
            for name,original in originals.items():setattr(agent,name,original)
        closed=distance-math.hypot(enemy['x']-seat.x,enemy['y']-seat.y)
        ok=responses>0 if blocked else seat.shots>0 or closed>5
        record('engagement_'+label,ok,f'weapon={weapon}, initial range={distance:.0f}m, target height={height:.1f}m, translation blocked={blocked}; target visible, ammo available, 10s response window. {seat.shots} shot requests; {closed:.1f}m closed; {responses} fire/reposition/recovery responses. Measured helper calls={calls}, enemy_selected={selected}, first_fight={first_fight}. Repeating forward input into a blockage without firing or a recovery response fails. Approximate fixture, not engine hit probability.')

    seat=Seat('attack',0,rifle());seat.yaw=0.
    bomb={'state':'carried','position':[seat.x,seat.y,0.],'carrier_seat':1}
    agent.init({'contract_id':'rsi-fps-5.5','seat':0,'role':0,'seed':1,'weights_dir':'.'})
    initial=(seat.x,seat.y);recovery=0
    for step in range(200):
        obs=seat.observation(1000+step,'live',bomb,None,[]);obs['seat']=0;obs['buy_deadline_tick']=0
        action=agent.act(obs)
        if not isinstance(action,dict):raise TypeError('Blocked navigation returned non-dict')
        if step>=40:
            recovery+=bool(action.get('jump') or abs(action.get('move_right') or 0)>.25 or (action.get('move_forward') or 0)<-.25 or (abs(action.get('yaw_rate') or 0)>.35 and abs(action.get('move_forward') or 0)>.2))
        seat.apply(action,bomb,None);seat.x,seat.y=initial;seat.vx=seat.vy=0.
    record('navigation_immobilized',recovery>0,f'{recovery} recovery/redirect responses after >=2s of commanded movement with unchanged position, no enemies or objective interaction. Tests response to immobilization, not proven escape.')


def combat_regressions(agent, record):
    """Stance/partial cover geometry and useful fire during continuous contact."""
    for name, crouch, parts, elevation in (
        ('crouched_chest', True, ['chest'], 0.),
        ('standing_abdomen', False, ['abdomen'], 1.4),
        ('head_only', False, ['head'], 0.),
        ('smg_cadence', False, ['chest', 'head', 'abdomen'], 0.)):
        agent.init({'contract_id':'rsi-fps-5.5','seat':7,'role':0,'seed':1,'weights_dir':'.'})
        seat = Seat('defend', 0, [{'id':'mp9','ammo':30,'reserve':90}, None, {'id':'knife'}])
        seat.x, seat.y, seat.yaw = 0., -24., 0.
        enemy = {'seat':1,'alive':True,'x':25.,'y':-24.,'z':elevation,
                 'crouch':crouch,'parts':parts,'hp':10000}
        bomb = {'state':'held','carrier':1}
        idle = worst_idle = 0.; first_hit = None
        for step in range(80):
            obs = seat.observation(2000+step, 'live', bomb, enemy, [])
            obs['seat'] = 7; obs['buy_deadline_tick'] = 0
            action = agent.act(obs)
            old_hits = seat.hits
            seat.apply(action, bomb, enemy)
            if seat.hits > old_hits:
                if first_hit is None: first_hit = step * DT
                idle = 0.
            elif first_hit is not None:
                idle += DT
                worst_idle = max(worst_idle, idle)
        accuracy = seat.hits / max(1, seat.shots)
        geometry_ok = seat.hits >= 4 and accuracy >= .7
        ok = geometry_ok and (name != 'smg_cadence' or worst_idle <= .45)
        record('combat_'+name, ok,
               f'{seat.hits}/{seat.shots} approximate visible-part hits in 4s, first hit={first_hit}s, '
               f'longest useful-fire gap={worst_idle:.2f}s; target crouch={crouch}, parts={parts}. '
               'Published stance samples with per-weapon cooldown, not engine ballistics or predicted kills.')


def moving_contact_regression(agent, folder, record):
    """Retain the qualified moving-entry volley and follow-up shot cadence."""
    agent.init({'contract_id': 'rsi-fps-5.5', 'seat': 0, 'role': 0, 'seed': 1, 'weights_dir': str(folder)})
    seat = Seat('attack', 0, rifle())
    seat.x, seat.y, seat.yaw = 0., -24., 0.
    seat.pitch, seat.vx = math.atan2(1.18 - 1.62, 18.), 3.4
    enemy = {'seat': 9, 'x': 18., 'y': -24., 'z': 0., 'hp': 10000, 'alive': True, 'parts': ['chest']}
    bomb = {'state': 'held', 'carrier': 1}
    shots, hits, motion, initial = [], [], [], []
    for step in range(40):
        observation = seat.observation(2000 + step, 'live', bomb, enemy, [])
        observation['buy_deadline_tick'] = 0
        action = agent.act(observation)
        if step < 2:
            initial.append((math.hypot(seat.vx, seat.vy), bool(action.get('fire'))))
        if action.get('move_forward') or action.get('move_right'):
            motion.append(step)
        previous_shots, previous_hits = seat.shots, seat.hits
        seat.apply(action, bomb, enemy)
        if seat.shots > previous_shots:
            shots.append(step)
        if seat.hits > previous_hits:
            hits.append(step)
    expected = [0, 2, 4, 6, 10, 12, 14, 16, 20, 22, 24, 26, 30, 32, 34, 36]
    compatible = initial == [(3.4, True), (0., False)] and shots == hits == expected and not motion
    record('moving_contact_cadence', compatible,
           f'Initial speed and fire={initial}, shots={shots}, hits={hits}, commanded movement steps={motion}.')


def navigation_regressions(agent, record):
    """Require escape/progress, including a stale unvalidated shortcut and jitter."""
    seat = Seat('attack', 0, rifle(), carrying=True)
    seat.x, seat.y, seat.yaw = 0., 6., 0.
    nav_map = {'nav': {'validated':False, 'nodes':[
        {'id':'start','position':[0.,6.,0.]},
        {'id':'blocked','position':[6.,6.,0.]},
        {'id':'around1','position':[0.,18.,0.]},
        {'id':'around2','position':[18.,18.,0.]},
        {'id':'goal','position':[24.,24.,0.]}], 'edges':[
        {'from':a,'to':b,'kind':'source-adjacency'} for a,b in
        [('start','blocked'),('blocked','goal'),('start','around1'),
         ('around1','around2'),('around2','goal')]]}, 'sites':MAP['sites']}
    # Both site choices share the fixture destination; no forced tactical choice.
    nav_map['sites'] = [{**site,'center':[24.,24.,0.]} for site in MAP['sites']]
    bomb = {'state':'held','carrier':7}
    agent.init({'contract_id':'rsi-fps-5.5','seat':7,'role':0,'seed':1,'weights_dir':'.'})
    closest = 100.; longest = dwell = 0.; anchor = (seat.x,seat.y)
    for step in range(600):
        obs = seat.observation(2000+step,'live',bomb,None,[])
        obs.update(seat=7,map=nav_map,buy_deadline_tick=0)
        action = agent.act(obs); seat.apply(action,bomb,None)
        distance = math.hypot(seat.x-24.,seat.y-24.); closest=min(closest,distance)
        if distance < 3.5: break
        if math.hypot(seat.x-anchor[0],seat.y-anchor[1]) > .6:
            anchor=(seat.x,seat.y); dwell=0.
        else:
            dwell+=DT; longest=max(longest,dwell)
    record('navigation_blocked_corner', closest < 3.5 and longest < 5.,
           f'Closest destination distance={closest:.2f}m, longest <0.6m net-progress interval={longest:.2f}s. '
           'The shortest source-adjacency route crosses a solid wall; a directed detour exists. '
           'A sidestep request alone cannot pass: the seat must reach the destination.')

    seat = Seat('attack',0,rifle()); seat.x,seat.y,seat.yaw=0.,-24.,0.
    agent.init({'contract_id':'rsi-fps-5.5','seat':7,'role':0,'seed':1,'weights_dir':'.'})
    run = longest_run = 0
    jitter_map = {'nav': {'nodes':[
        {'id':'start','position':[0.,-24.,0.]},
        {'id':'next','position':[0.,-12.,0.]},
        {'id':'goal','position':[0.,24.,0.]}], 'edges':[
        {'from':'start','to':'next','kind':'walk'},
        {'from':'next','to':'goal','kind':'walk'}]},
        'sites':[{**site,'center':[0.,24.,0.]} for site in MAP['sites']]}
    for step in range(240):
        # Collision jitter must not masquerade as route progress.
        seat.x=.04*math.sin(step);seat.y=-24.+.04*math.cos(step)
        seat.vx=seat.vy=0.
        obs=seat.observation(2000+step,'live',{'state':'held'},None,[])
        obs.update(seat=7,map=jitter_map)
        action=agent.act(obs)
        goal_yaw=math.atan2(-(24.-seat.y),-seat.x)
        fwd=action.get('move_forward',0);right=action.get('move_right',0)
        dx=math.cos(seat.yaw)*fwd+math.sin(seat.yaw)*right
        dy=-math.sin(seat.yaw)*fwd+math.cos(seat.yaw)*right
        heading=math.atan2(-dy,dx)
        diversion=abs((heading-goal_yaw+math.pi)%(2*math.pi)-math.pi)>.6 and math.hypot(dx,dy)>.2
        run=run+1 if diversion and step>=40 else 0;longest_run=max(longest_run,run)
        # Rotate normally while translation is obstructed.
        seat.yaw+=clip(action.get('yaw_rate',0),-1,1)*TURN*DT
    record('navigation_jitter_recovery',longest_run*DT>=.4,
           f'Longest committed redirection={longest_run*DT:.2f}s under <0.1m position jitter; '
           'a single strafe callback is insufficient. This is a response test, not proof of escape.')


def navigation_edge_regression(agent,record):
    build=getattr(agent,'build_nav',None)
    if not callable(build):
        return  # Other architectures are evaluated by the navigation rollouts.
    reversed_kinds=[]
    for kind in ('walk','crouch','jump','source-adjacency','source','drop','ladder'):
        _,_,graph=build({'nav':{'nodes':[{'id':'a','position':[0.,0.,0.]},{'id':'b','position':[1.,0.,0.]}],
                              'edges':[{'from':'a','to':'b','kind':kind}]}})
        if any(edge.get('to')=='a' for edge in graph.get('b',[])):reversed_kinds.append(kind)
    record('navigation_edge_direction',reversed_kinds==['walk'],
           f'Reverse edges added for {reversed_kinds}. The supplied Python kit reverses only walk; '
           'other edge directions do not establish reverse traversability. Do not claim reverse crouch/jump/source paths from the old prompt.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--package', type=Path)
    parser.add_argument('--contract-only', action='store_true')
    parser.add_argument('--preserve-peek', action='store_true')
    parser.add_argument('--plan-only', action='store_true')
    parser.add_argument('--study-release', type=Path)
    parser.add_argument('--study-archive', type=Path)
    parser.add_argument('--study-bundle')
    parser.add_argument('--study-version')
    parser.add_argument('--study-submission')
    parser.add_argument('--study-match')
    parser.add_argument('--study-contract')
    parser.add_argument('--study-research-only', action='store_true')
    args = parser.parse_args()
    if not args.plan_only:
        return run_gate(args, args.folder)
    if args.package is None:
        parser.error('--plan-only requires the exact --package ZIP')

    from coach import fps_plan, fps_preservation_plan
    from coach.fps_live_budget import package_identity
    from coach.fps_mirage_seat2 import _package_folder

    path = args.package.resolve()
    with _study_scope(args, parser):
        try:
            archive = path.read_bytes()
            identity = fps_plan.verify(archive)
            args.package = path
            args.preserve_peek = True
            with _package_folder(path, archive) as candidate, fps_preservation_plan.workspace(candidate) as fixture:
                identity['fixture_plan_sha256'] = fps_preservation_plan.STRATEGY_SHA256
                identity['fixture_members_sha256'] = package_identity(fixture)['sha256']
                previous = Path.cwd()
                try:
                    os.chdir(fixture)
                    return run_gate(args, fixture, candidate=candidate, identity=identity)
                finally:
                    os.chdir(previous)
        except (OSError, ValueError, TypeError) as exc:
            return finish([{'name': 'package_integrity', 'ok': False, 'detail': str(exc)}], {})


def _study_scope(args, parser):
    """Opt-in guard: assess an inactive or verified monitored release only when its identity is proven."""
    from contextlib import nullcontext

    if args.study_release is not None and args.study_archive is not None:
        parser.error('Use either --study-release or --study-archive, not both')
    if args.study_release is not None:
        if not (args.study_bundle and args.study_version and args.study_submission):
            parser.error('--study-release requires --study-bundle, --study-version and --study-submission')
        from coach import fps_plan
        study = fps_plan.release_reference(args.study_release, expected_bundle=args.study_bundle,
                                           expected_version=args.study_version,
                                           expected_submission=args.study_submission)
        return fps_plan.study_scope(study)
    if args.study_archive is not None:
        if not (args.study_bundle and args.study_version and args.study_match):
            parser.error('--study-archive requires --study-bundle, --study-version and --study-match')
        from coach import fps_plan
        study = fps_plan.played_research_reference(
            args.study_archive.read_bytes(),
            version_id=args.study_version,
            bundle_sha256=args.study_bundle,
            match_id=args.study_match,
            research_only=args.study_research_only,
            contract_id=args.study_contract,
        )
        return fps_plan.study_scope(study)
    return nullcontext()


def contract_actions(agent, folder, record):
    for side in ('attack', 'defend'):
        agent.init({'contract_id': 'rsi-fps-5.5', 'seat': 0, 'role': 0, 'seed': 1, 'weights_dir': str(folder)})
        probe = Seat(side, 16000, rifle(), carrying=side == 'attack', kit=True)
        bomb = {'state': 'carried', 'carrier_seat': 0, 'position': [probe.x, probe.y, 0.]}
        action = agent.act(probe.observation(FREEZE_TICKS, 'live', bomb, None, []))
        problem = action_error(action)
        record('action_contract_' + side, not problem, problem or 'act returned a legal action.')
    return not getattr(agent, '_gate_empty_errors', [])


def run_gate(args, folder, *, candidate=None, identity=None):
    checks = []
    facts = {}

    def record(name, ok, detail):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    if candidate is not None:
        facts['plan_and_preservation_identity'] = identity
        record('package_integrity', True, json.dumps(identity, sort_keys=True))
        try:
            candidate_agent = load_agent(candidate)
            clean = contract_actions(candidate_agent, candidate, record)
            record('action_contract_runtime_errors', clean, 'Suppressed live exceptions remain contract failures.')
        except Exception:
            record('runtime', False, traceback.format_exc(limit=4).strip())
            return finish(checks, facts)
        from coach import fps_ct_hold_baseline, fps_peek_preaim_baseline, fps_plan
        if fps_plan.is_map_schema(identity['schema']):
            holds = fps_ct_hold_baseline.check(candidate, identity)
            facts[fps_ct_hold_baseline.CHECK] = holds
            record(fps_ct_hold_baseline.CHECK, holds['ok'], holds['detail'])
            timing = fps_peek_preaim_baseline.check(candidate, identity)
            if timing is not None:
                facts[fps_peek_preaim_baseline.CHECK] = timing
                record(fps_peek_preaim_baseline.CHECK, timing['ok'], timing['detail'])

    def preserve_navigation():
        from coach import fps_mirage_seat2, fps_plan
        name = 'fps_mirage_seat2_obstruction'
        replay = (fps_mirage_seat2.check_fixed_map_plan(args.package, identity)
                  if identity and fps_plan.is_map_schema(identity['schema'])
                  else fps_mirage_seat2.check_packaged_agent(args.package or folder))
        facts[name] = replay
        detail = replay['detail']
        if replay.get('identity'):
            detail += ' | ' + json.dumps(replay['identity'], sort_keys=True)
        record(name, replay['ok'], detail)

        if not args.preserve_peek:
            return
        from coach import fps_side_peek
        from coach.fps_compare import load
        peek = fps_side_peek.audit(folder, load)
        if identity is not None:
            peek['identity'] = {**peek.get('identity', {}), **identity}
        facts['fps_peek_preservation'] = peek
        detail = peek.get('reason')
        if peek['status'] == 'measured':
            detail = f"{peek['passed']}/{peek['total']} side-opening, long-bend and control cases passed."
            failures = [f"{row['id']} ({', '.join(row['failures'])})" for row in peek['cases'] if not row['ok']]
            if failures:
                detail += ' ' + ' / '.join(failures)
        if identity is not None and detail:
            detail += ' | ' + json.dumps(peek['identity'], sort_keys=True)
        record('fps_peek_preservation', peek['ok'], detail or 'Peek fixtures unavailable')

    source = (folder / "agent.py").read_text()
    try:
        compile(source, "agent.py", "exec")
        record("syntax", True, f"{len(source.encode())} bytes compiles")
    except SyntaxError as exc:
        record("syntax", False, f"line {exc.lineno}: {exc.msg}")
        return finish(checks, facts)

    try:
        agent = load_agent(folder)
    except Exception:
        record("import", False, traceback.format_exc(limit=3).strip())
        return finish(checks, facts)
    for hook in ("init", "act"):
        if not callable(getattr(agent, hook, None)):
            record("import", False, f"agent.py does not define {hook}()")
            return finish(checks, facts)
    try:
        agent.init({"contract_id": "rsi-fps-5.5", "seat": 0, "role": 0, "seed": 1, "weights_dir": str(folder)})
        record("init", True, "accepted rsi-fps-5.5")
    except Exception:
        record("init", False, traceback.format_exc(limit=3).strip())
        return finish(checks, facts)

    strategy = {}
    try:
        import strategy as book
        strategy = dict(getattr(book, "STRATEGY", {}))
    except Exception:
        record("strategy", False, "strategy.py did not import")
    facts["strategy"] = strategy.get("name")
    if args.contract_only and candidate is None:
        try:
            clean = contract_actions(agent, folder, record)
            record('runtime_errors', clean, 'Suppressed live exceptions remain contract failures')
        except Exception:record('runtime',False,traceback.format_exc(limit=4).strip())
        preserve_navigation()
        return finish(checks,facts)
    site = strategy.get("default_site") or "B"

    try:
        engagement_matrix(agent,record)
        trigger_cycle(agent,record)
        combat_regressions(agent,record)
        if candidate is not None:
            moving_contact_regression(agent, folder, record)
        navigation_regressions(agent,record)
        navigation_edge_regression(agent,record)
        if strategy.get('buy_style') == 'full_rifle':
            tactical_regressions(agent,record)
        objective_regressions(agent,record)
        # Fund a rifle and protection so a zero-spend pistol round can still
        # satisfy the check for an executable purchase.
        buy_cash = 5000
        buy_seat = Seat("attack", buy_cash, [None, {"id": "pistol", "ammo": 12}, {"id": "knife"}])
        bomb = {"state": "carried", "position": [buy_seat.x, buy_seat.y, 0.0], "carrier_seat": 0}
        run_round(agent, buy_seat, bomb, ticks=FREEZE_TICKS + 60)
        record("buy", bool(buy_seat.bought), f"bought {buy_seat.bought or 'nothing'} with {buy_cash} cash")
        facts["bought"] = buy_seat.bought

        attack = Seat("attack", 16000, rifle(), carrying=True)
        attack.carrying = True
        bomb = {"state": "carried", "position": [attack.x, attack.y, 0.0], "carrier_seat": 0}
        run_round(agent, attack, bomb, goal=SITES[site]["center"])
        target = SITES[site]["center"]
        final = math.hypot(attack.x - target[0], attack.y - target[1])
        facts["attack"] = {
            "site": site,
            "travel_m": round(attack.travel, 1), "idle_ticks": attack.idle,
            "empty_ticks": attack.empty, "final_dist_to_site": round(final, 1),
            "closest_dist_to_site": round(attack.closest[site], 1), "bomb": bomb["state"],
            "move_ticks": attack.move_ticks, "toward_site_ticks": attack.toward_ticks,
        }
        record(
            "attack_moves", attack.travel > 20.0,
            f"travelled {attack.travel:.1f} m; {attack.idle} ticks with no move/fire/use; "
            f"{attack.empty} ticks returned an empty action; ended {final:.1f} m from site {site}. "
            f"Of {FREEZE_TICKS + LIVE_TICKS} ticks, {attack.move_ticks} issued movement and only "
            f"{attack.toward_ticks} moved toward the site. "
            f"Action counts: {top_counts(attack.hist)}.",
        )
        record(
            "plant_gated", attack.plant_outside < 50,
            f"sent use=plant on {attack.plant_outside} ticks while outside every site, "
            f"and {attack.plant_outside_still} of those ticks had no move_forward or move_right. "
            f"A plant sent out of range does nothing and replaces the movement the seat needed.",
        )
        record(
            "attack_reaches_site", attack.closest[site] <= SITES[site]["radius"],
            f"closest approach to site {site} was {attack.closest[site]:.1f} m, radius {SITES[site]['radius']}",
        )
        record("attack_plants", bomb["state"] == "planted", f"bomb state {bomb['state']}")

        defend = Seat("defend", 16000, rifle(), kit=True)
        bomb = {"state": "planted", "position": [24.0, 24.0, 0.0], "carrier_seat": None}
        run_round(agent, defend, bomb, goal=bomb["position"])
        left = math.hypot(defend.x - 24.0, defend.y - 24.0)
        facts["defend"] = {
            "travel_m": round(defend.travel, 1), "idle_ticks": defend.idle,
            "bomb": bomb["state"], "defuse_ticks": defend.defuse_ticks,
            "final_dist_to_bomb": round(left, 1), "toward_bomb_ticks": defend.toward_ticks,
        }
        record(
            "defend_defuses", bomb["state"] == "defused",
            f"bomb state {bomb['state']}; travelled {defend.travel:.1f} m; "
            f"ended {left:.1f} m from the bomb; {defend.defuse_ticks} defuse ticks accumulated; "
            f"{defend.toward_ticks} of {defend.move_ticks} movement ticks went toward the bomb. "
            f"Action counts over the round: {top_counts(defend.hist)}",
        )

        duel = Seat("attack", 16000, rifle())
        duel.x, duel.y, duel.yaw = 0.0, 0.0, 0.0
        enemy = {"seat": 7, "x": 10.0, "y": 0.0, "z": 0.0, "yaw": math.pi, "hp": 100,
                 "alive": True, "parts": ["head", "chest"]}
        bomb = {"state": "dropped", "position": [0.0, -24.0, 0.0], "carrier_seat": None}
        run_round(agent, duel, bomb, enemy=enemy, ticks=FREEZE_TICKS + 400)
        facts["duel"] = {"shots": duel.shots, "hits": duel.hits, "enemy_hp": enemy.get("hp", 0)}
        record("duel_fires", duel.shots > 0 and duel.hits > 0,
               f"{duel.shots} shots, {duel.hits} hits, enemy hp {enemy.get('hp', 0)}")

        dry = Seat("attack", 16000, rifle(ammo=0))
        dry.x, dry.y, dry.yaw = 0.0, 0.0, 0.0
        enemy = {"seat": 7, "x": 10.0, "y": 0.0, "z": 0.0, "yaw": math.pi, "hp": 100,
                 "alive": True, "parts": ["head", "chest"]}
        bomb = {"state": "dropped", "position": [0.0, -24.0, 0.0], "carrier_seat": None}
        run_round(agent, dry, bomb, enemy=enemy, ticks=FREEZE_TICKS + 300)
        facts["reload"] = {"reloads": dry.reloads, "ammo_after": dry.ammo()}
        record("duel_reloads", dry.reloads > 0,
               f"started with 0 rifle ammo, issued {dry.reloads} reload actions, "
               f"ended with {dry.ammo()} ammo")

        spray = Seat("attack", 16000, rifle())
        spray.x, spray.y, spray.yaw = 0.0, 0.0, 0.0
        enemy = {"seat": 7, "x": 18.0, "y": 0.0, "z": 0.0, "yaw": math.pi, "hp": 1000,
                 "alive": True, "parts": ["head", "chest"]}
        bomb = {"state": "dropped", "position": [0.0, -24.0, 0.0], "carrier_seat": None}
        run_round(agent, spray, bomb, enemy=enemy, ticks=FREEZE_TICKS + 600)
        accuracy = spray.hits / spray.shots if spray.shots else 0.0
        facts["aim"] = {"shots": spray.shots, "hits": spray.hits, "accuracy": round(accuracy, 3)}
        record("aim_control", spray.shots >= 12 and accuracy >= 0.6,
               f"{spray.shots} shots, {spray.hits} hits, {accuracy:.0%} accuracy under "
               f"{RECOIL_YAW}/{RECOIL_PITCH} recoil per shot. Holding fire without compensating "
               "drifts off target; burst discipline and recoil compensation keep it on.")

        # Peek frequency and seat-dependent departure are tactical experiments,
        # not requirements for a legal, functioning policy.

        # Every seat can become the carrier; the production seat is not fixed at zero.
        for seat_id in range(10):
            carrier = Seat("attack", 16000, rifle(), carrying=True)
            bomb = {"state": "carried", "position": [carrier.x, carrier.y, 0.0],
                    "carrier_seat": seat_id}
            run_round(agent, carrier, bomb, goal=SITES[site]["center"], seat_id=seat_id)
            record(f"carrier_seat_{seat_id}", bomb["state"] == "planted",
                   f"seat {seat_id}: bomb {bomb['state']}, closest {carrier.closest[site]:.2f}m")
            record(f"departure_seat_{seat_id}", getattr(carrier, "early_moves", 0) == 0,
                   f"seat {seat_id}: {getattr(carrier, 'early_moves', 0)} movement ticks before "
                   "live phase; only the actual buy freeze prohibits movement")

        suppressed = getattr(agent, "_gate_empty_errors", [])
        examples = list(dict.fromkeys(item for group in suppressed for item in group))[:5]
        record("runtime_errors", not suppressed,
               f"{len(suppressed)} live decisions returned empty actions after suppressed exceptions. "
               + "; ".join(examples))
        unknown = sorted(SEEN_KEYS - ACTION_KEYS)
        facts["unknown_keys"] = unknown
        record("action_keys", not unknown,
               f"unsupported keys {unknown}" if unknown else "every action key is in the engine vocabulary")
    except Exception:
        record("runtime", False, traceback.format_exc(limit=4).strip())

    preserve_navigation()
    return finish(checks, facts)


def top_counts(hist, limit=7):
    ranked = sorted(hist.items(), key=lambda item: item[1], reverse=True)[:limit]
    return ", ".join(f"{name} x{count}" for name, count in ranked) or "none"


def finish(checks, facts):
    failed = [item for item in checks if not item["ok"]]
    lines = [
        "LOCAL GATE: deterministic fixture, an approximation of the engine, not the engine.",
        f"Fixture map: {len(MAP['nav']['nodes'])} nav nodes, {len(MAP['nav']['edges'])} directed edges, "
        f"{len(MAP['sites'])} sites whose center is an [x,y,z] list. There is no landmark, spawn-name "
        f"or point-of-interest field. A solid wall blocks the straight line from spawn to site A.",
    ]
    for item in checks:
        lines.append(f"{'PASS' if item['ok'] else 'FAIL'} {item['name']}: {item['detail']}")
    lines.append(f"{len(checks) - len(failed)} of {len(checks)} checks passed.")
    print(json.dumps({"ok": not failed, "checks": checks, "facts": facts, "report": "\n".join(lines)}))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
