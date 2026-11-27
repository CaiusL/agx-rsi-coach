import unittest
import json
import tempfile
from pathlib import Path
from coach.performance_watch import completed,progress,refresh


class PerformanceWatchTests(unittest.TestCase):
    def test_achieved_game_stops_refreshing_while_other_game_continues(self):
        achieved={'met':True,'current':2,'required':2,'achieved_at':'earlier',
                  'window':[{'match_id':'first'},{'match_id':'second'}],
                  'witness_matches':['first','second']}
        with tempfile.TemporaryDirectory() as folder:
            store=Path(folder)/'watch.json';store.write_text(json.dumps({'games':{'racing':achieved}}))
            report=refresh({'fps':{},'racing':{}},store)
        self.assertEqual(report['games']['racing'],achieved)
        self.assertFalse(report['games']['fps']['met']);self.assertFalse(report['complete'])

    def test_fps_requires_consecutive_real_wins(self):
        rows=[{'match_id':str(i),'outcome':r} for i,r in enumerate(('win','loss','win'))]
        self.assertFalse(progress('fps',rows)['met'])
        rows.append({'match_id':'next','outcome':'win'})
        self.assertTrue(progress('fps',rows)['met'])

    def test_two_podiums_must_remain_inside_last_four_races(self):
        rows=[{'match_id':str(i),'position':p} for i,p in enumerate((2,7,5,3))]
        self.assertTrue(progress('racing',rows)['met'])
        rows.append({'match_id':'next','position':8})
        self.assertFalse(progress('racing',rows)['met'])

    def test_result_reused_by_slots_is_counted_once_and_failed_matches_are_excluded(self):
        row={'match_id':'one','created_at':'2026-11-16T12:00:00Z','status':'succeeded','team':0,'round_wins':[13,3]}
        state={'match_outcomes':[row,{'match_id':'void','status':'failed'}],'A':{'last':row},'B':{'last':row}}
        rows=completed(state,'fps')
        self.assertEqual(len(rows),1);self.assertEqual(progress('fps',rows)['current'],1)

    def test_authoritative_race_place_is_used_before_stale_rank_array(self):
        row={'match_id':'race','status':'succeeded','rank':7,'seat':1,
             'recording':{'facts':{'finish_position':2,'finished':True}}}
        self.assertEqual(completed({'B':{'last':row}},'racing')[0]['position'],2)


if __name__=='__main__':unittest.main()
