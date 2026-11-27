"""Post-match kill benchmark. Survival alone never increases this score."""
import json

OBJECTIVE=('Close the kill gap to the match top fragger; tying or leading earns the highest contribution score. '
           'Useful kills and encounter access come before K/D. Fewer deaths are secondary and do not compensate '
           'for fewer kills or avoiding combat. Preserve bomb objectives and legal, useful engagements.')


def benchmark(focus):
    public=focus.get('public_analysis') or {};own=focus.get('seat')
    missing={'status':'unavailable','score':None,'top_kills':None,'kill_gap':None,'kill_ratio':None,'is_top_frag':None}
    if (public.get('status')!='verified' or public.get('match_id')!=focus.get('match_id') or
            public.get('our_seat')!=own):return missing
    rows=public.get('players') or []
    if (len(rows)!=10 or {p.get('seat') for p in rows}!=set(range(10)) or
            any(type(p.get('kills')) is not int or p['kills']<0 for p in rows)):return missing
    player=next((p for p in rows if p['seat']==own),None)
    if player is None:return missing
    kills=player['kills'];top=max(p['kills'] for p in rows);ratio=kills/top if top else 0.
    leading=bool(top>0 and kills==top)
    return {'status':'verified','source_match_id':focus['match_id'],'own_kills':kills,'top_kills':top,
        'top_frag_seats':[p['seat'] for p in rows if p['kills']==top] if top else [],
        'kill_gap':top-kills,'kill_ratio':round(ratio,4),'is_top_frag':leading,
        'score':round(80*ratio+(20 if leading else 0),2),
        'formula':'80 × own kills / match top kills + 20 for tied/sole top frag; all-zero matches score 0.',
        'limits':'Post-match diagnostic reward, not an engine rating or a prediction of candidate kills. '
                 'Deaths do not raise this score. Different opponents, teams and match lengths confound comparisons.'}


def evidence(focus):
    return 'FPS CONTRIBUTION BENCHMARK: '+OBJECTIVE+'\n'+json.dumps(benchmark(focus),ensure_ascii=False)
