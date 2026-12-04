_rsi_base_act,_rsi_base_init,_rsi_ws=act,init,None
def init(context):
 global _rsi_ws
 _rsi_ws=None;_rsi_base_init(context)
def _rsi_weather(o):
 global _rsi_ws
 w=o.get('weather');m=w.get('track_wetness') if isinstance(w,dict) else None
 if type(m) not in (int,float) or not 0<=m<=1:_rsi_ws=None;return
 ph,t,tr=o.get('phase'),o.get('time'),w.get('condition')
 tr=tr if tr in ('wetting','drying') else None
 if type(t) in (int,float):
  a,s,p=m,t,(None,t)
  if _rsi_ws and _rsi_ws[0]==ph:
   _,a,s,p=_rsi_ws;d=m-a
   if t<s:a,s,p=m,t,(None,t)
   elif abs(d)>=.001:a,s,p=m,t,('wetting' if d>0 else 'drying',t)
   elif t-s>2:a,s=m,t
  _rsi_ws=ph,a,s,p
  if tr is None and 0<=t-p[1]<=2:tr=p[0]
 return tr or ('saturated' if m>=.95 else 'wet' if m>=.5 else 'damp' if m>.05 else 'dry')
def _rsi_updates(d,k,p):
 df=getattr(d,'_rsi_defaults',None)
 if df is None:df=d._rsi_defaults=dict(d.ctrl)
 if getattr(d,'_rsi_weather_profile',False)==p:return
 d._rsi_weather_profile,d._rsi_track=p,k
 wp=STRATEGY.get('weather_profiles',{});ov={**wp.get(p,{}),**wp.get(f'{k}:{p}',{})}
 ks={x for n,v in wp.items() if ':' not in n or n.startswith(k+':') for x in v}
 for x in ks:d.ctrl[x]=ov.get(x,df[x])
 if 'stops' in ks:d.ctrl['wet_stops']=list(d.ctrl['stops'])
def act(o):
 global _driver,_track_id
 try:k=_track_id if _driver is not None else select_track(o)
 except (ValueError,TypeError,KeyError,AttributeError):return _rsi_base_act(o)
 p=_rsi_weather(o)
 if k and k not in _drivers and '_load_main' in globals():_driver,_track_id=_load_main(k),k
 if k in _drivers:
  d,pt=_drivers[k],o.get('phase_tick')
  d._rsi_launch=o.get('phase')=='race' and type(pt) is int and 0<=pt<900
  _rsi_updates(d,k,p)
 return _rsi_base_act(o)
