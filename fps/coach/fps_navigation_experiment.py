"""Reproducible paired whole-route diagnostics, with no strategy-state mutation."""
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path

from coach import fps_full_navigation as navigation
from coach.experiment_paths import new_fps_run
from coach.public_match_data import save


def run(baseline_source,candidate_source,book,output,*,candidate_book=None,map_ids=None,case_ids=None,reuse=False):
    output=Path(output);output.mkdir(parents=True,exist_ok=True)
    map_ids=list(map_ids or ());case_ids=list(case_ids or ())
    reports={}
    for name,source,strategy in (('baseline',baseline_source,book),('candidate',candidate_source,candidate_book or book)):
        directory=output/name;directory.mkdir(parents=True,exist_ok=True)
        (directory/'agent.py').write_text(source)
        save(directory/'strategy.json',strategy)
        expected=navigation.identity(source,strategy)
        selection={'map_ids':sorted(set(map_ids)),'case_ids':sorted(set(case_ids)),'complete_suite':False} if map_ids or case_ids else None
        cached={}
        if reuse:
            try:cached=json.loads((directory/'agent.json').read_text())
            except (OSError,ValueError):pass
        if (cached.get('status')=='measured' and cached.get('selection')==selection and
                all(cached.get(k)==v for k,v in expected.items())):
            reports[name]=cached
        else:
            reports[name]=navigation.measure(source,strategy,map_ids=map_ids,case_ids=case_ids,output_dir=directory)
        print(json.dumps({'controller':name,**{k:reports[name].get(k) for k in
              ('case_count','arrivals','route_arrivals','objective_completions','prompt_completions','errors')}}),flush=True)
    comparison=navigation.compare_reports(reports['baseline'],reports['candidate'])
    comparison['experiment_at']=datetime.now(timezone.utc).isoformat()
    comparison['report_paths']={name:str((output/name/'agent.json').resolve()) for name in reports}
    save(output/'comparison.json',comparison)
    return comparison


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline',type=Path,required=True,help='Exact baseline agent.py source')
    parser.add_argument('--candidate',type=Path,required=True,help='Actual candidate agent.py source')
    parser.add_argument('--book',type=Path,required=True,help='Baseline strategy JSON (also candidate unless overridden)')
    parser.add_argument('--candidate-book',type=Path)
    parser.add_argument('--output',type=Path,help='Output directory (default: a new run under state/experiments/fps)')
    parser.add_argument('--map',action='append',default=[],dest='map_ids',help='Exact public map ID; repeatable')
    parser.add_argument('--case',action='append',default=[],dest='case_ids',help='Exact case ID; repeatable')
    parser.add_argument('--reuse',action='store_true',help='Reuse only complete reports with identical source/asset/evaluator/case identity')
    args=parser.parse_args()
    baseline=args.baseline.read_text()
    candidate=args.candidate.read_text()
    book=json.loads(args.book.read_text())
    candidate_book=json.loads(args.candidate_book.read_text()) if args.candidate_book else None
    output=args.output if args.output is not None else new_fps_run('navigation')
    result=run(baseline,candidate,book,output,candidate_book=candidate_book,
               map_ids=args.map_ids,case_ids=args.case_ids,reuse=args.reuse)
    print(json.dumps({'comparison':str((output/'comparison.json').resolve()),
                      **{k:result.get(k) for k in ('compatible','arrival_change','route_arrival_change','prompt_completion_change','lost_cases')}}))
    if not result['compatible']:raise SystemExit(1)


if __name__=='__main__':main()
