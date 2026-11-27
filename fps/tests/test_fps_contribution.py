import copy
import unittest
from coach import fps_contribution as contribution,awareness,fps_quality


def focus(kills=1,deaths=5,top=20):
    players=[{'seat':s,'kills':kills if s==3 else top if s==0 else 0,'deaths':deaths if s==3 else 0} for s in range(10)]
    return {'match_id':'match','seat':3,'recording':{'facts':{'our_kills':kills,'our_deaths':deaths}},
        'public_analysis':{'status':'verified','match_id':'match','our_seat':3,'players':players}}


class ContributionTests(unittest.TestCase):
    def test_reducing_deaths_without_more_kills_never_improves_reward(self):
        a=contribution.benchmark(focus(1,5));b=contribution.benchmark(focus(1,0))
        self.assertEqual(a['score'],b['score']);self.assertEqual(a['score'],4.)

    def test_more_kills_closes_gap_and_tied_top_frag_gets_highest_reward(self):
        a=contribution.benchmark(focus(1));b=contribution.benchmark(focus(10));top=contribution.benchmark(focus(20))
        self.assertGreater(b['score'],a['score']);self.assertLess(b['kill_gap'],a['kill_gap'])
        self.assertEqual(top['score'],100.);self.assertEqual(top['top_frag_seats'],[0,3])

    def test_no_kills_in_the_entire_match_does_not_get_a_top_frag_bonus(self):
        result=contribution.benchmark(focus(0,0,0))
        self.assertEqual(result['score'],0.);self.assertFalse(result['is_top_frag'])

    def test_incomplete_foreign_or_wrong_seat_data_stays_unknown(self):
        for field,value in [('players',[]),('match_id','other'),('our_seat',7)]:
            row=focus();row['public_analysis'][field]=value
            self.assertIsNone(contribution.benchmark(row)['score'])

    def test_same_benchmark_is_visible_in_awareness_and_model_evidence(self):
        row=focus(8,6,29);before=copy.deepcopy(row)
        result=awareness.metrics('fps',row)['contribution']
        self.assertEqual(result['kill_gap'],21);self.assertIn('"kill_gap": 21',contribution.evidence(row))
        self.assertEqual(before,row)

    def test_withholding_useful_fire_does_not_get_fire_discipline_gain(self):
        baseline={'mean_aim_error_rad':.05,'aligned_ready_fire':10,'unsafe_fire':5,'conflicting_fire':0}
        candidate={**baseline,'aligned_ready_fire':8,'unsafe_fire':0}
        gains,regressions=fps_quality.comparison(baseline,candidate)
        self.assertNotIn('fire_discipline',gains);self.assertIn('aligned_ready_fire',regressions)


if __name__=='__main__':unittest.main()
