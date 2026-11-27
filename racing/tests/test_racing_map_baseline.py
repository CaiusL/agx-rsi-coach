import copy
import unittest
from coach.racing_map_baseline import estimate


class MapBaselineTests(unittest.TestCase):
    def inputs(self):
        data={'length_m':300.,'centerline':[{'s_m':s,'curvature_1pm':k,'grade_dz_ds':g,
             'half_width_left_m':6.,'half_width_right_m':6.} for s,k,g in [(0,.01,.1),(100,0.,0.),(200,-.01,-.1)]]}
        plan={'L':300.,'n_nodes':3,'ds':100.,'dry_mass':800.,'reference_fuel':10.,'wheelbase':3.,'steer_max':.5,
              'compound_speeds':{'soft':[[30.,20.,10.],[28.,18.,8.],[26.,16.,7.],[24.,14.,6.],[22.,12.,5.]]}}
        return data,plan,{'fuel_load_kg':10.,'race_margin':1.}

    def test_geometry_sign_and_reference_braking_do_not_claim_pedal_commands(self):
        result=estimate(*self.inputs(),0.)['reference_samples']
        self.assertGreater(result[0]['geometric_steer_ff'],0)
        self.assertLess(result[2]['geometric_steer_ff'],0)
        self.assertGreater(result[0]['grade_compensation_mps2'],0)
        self.assertLess(result[0]['net_acceleration_demand_mps2'],0)
        self.assertNotIn('brake',result[0]);self.assertNotIn('throttle',result[0])

    def test_dry_damp_and_wet_interpolate_the_given_envelope(self):
        inputs=self.inputs()
        self.assertEqual(estimate(*inputs,0.)['reference_samples'][0]['target_speed_mps'],30.)
        self.assertEqual(estimate(*inputs,.25)['reference_samples'][0]['target_speed_mps'],28.)
        self.assertEqual(estimate(*inputs,1.)['reference_samples'][0]['target_speed_mps'],22.)

    def test_mismatched_asset_station_scale_and_nonfinite_geometry_fail(self):
        data,plan,book=self.inputs();plan['L']=310.
        with self.assertRaisesRegex(ValueError,'station'):estimate(data,plan,book,0.)
        data,plan,book=self.inputs();data['centerline'][1]['curvature_1pm']=float('nan')
        with self.assertRaisesRegex(ValueError,'geometry'):estimate(data,plan,book,0.)

    def test_unmodelled_controller_gain_is_not_a_fabricated_speed_gain(self):
        data,plan,book=self.inputs();original=copy.deepcopy(book)
        old=estimate(data,plan,book,0.);book['yaw_gain']=.5
        self.assertEqual(old,estimate(data,plan,book,0.))
        self.assertNotIn('yaw_gain',original)


if __name__=='__main__':unittest.main()
