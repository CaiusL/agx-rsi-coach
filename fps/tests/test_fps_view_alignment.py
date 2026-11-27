import math
import unittest
from coach import fps_tactics,fps_context,prompts


class TransitReference:
    def init(self,context):self.calls=0
    def act(self,obs):
        self.calls+=1;me=obs['me'];target=obs['bomb'].get('position') or obs['map']['sites'][0]['center']
        dx,dy=target[0]-me['x'],target[1]-me['y'];distance=math.hypot(dx,dy)
        error=(math.atan2(-dy,dx)-me['yaw']+math.pi)%(2*math.pi)-math.pi
        if distance<2.5:return {'move_forward':0,'use':'defuse'}
        return {'yaw_rate':max(-1,min(1,error/.15)),'move_forward':.85 if abs(error)<.5 else 0}


class ParkedReference(TransitReference):
    def act(self,obs):return {}


class RearTransitReference(TransitReference):
    def act(self,obs):
        me=obs['me'];target=obs['bomb'].get('position') or obs['map']['sites'][0]['center'];dx,dy=target[0]-me['x'],target[1]-me['y']
        if math.hypot(dx,dy)<2.5:return {'use':'defuse'}
        error=(math.atan2(-dy,dx)+math.pi-me['yaw']+math.pi)%(2*math.pi)-math.pi
        return {'yaw_rate':max(-1,min(1,error/.15)),'move_forward':-.85}


class MovingRearCheckReference(TransitReference):
    def act(self,obs):
        if self.calls<16:
            self.calls+=1
            return {'move_right':1,'yaw_rate':0}
        return super().act(obs)


class ViewAlignmentTests(unittest.TestCase):
    def check_policy(self,policy):
        rows=[];fps_tactics.navigation_view_alignment(policy,lambda *r:rows.append(r));return rows[0]

    def test_rotated_route_completion_with_forward_view_passes(self):
        self.assertTrue(self.check_policy(TransitReference())[1])

    def test_hiding_and_continuous_rear_facing_progress_cannot_pass(self):
        self.assertFalse(self.check_policy(ParkedReference())[1])
        self.assertFalse(self.check_policy(RearTransitReference())[1])

    def test_brief_moving_rear_peek_cannot_hide_in_long_route_totals(self):
        result=self.check_policy(MovingRearCheckReference())
        self.assertFalse(result[1])
        self.assertIn('entry_moving_away_view_s',result[2])

    def test_measured_orientation_failure_prioritizes_navigation_instead_of_shooting(self):
        view=fps_context.development({'tactical_fixtures':{'baseline':[
            {'name':'navigation_view_alignment','ok':False,'detail':'rear-facing transit'}]}})
        self.assertEqual(view['measurements'][0]['priority_domain'],'navigation_recovery')
        self.assertEqual(view['measurements'][0]['metric'],'navigation_view_alignment')
        contract=prompts.navigation_repair_contract('FAIL navigation_view_alignment')
        self.assertIn('Preserve fight exactly',contract)
        self.assertIn('brief rear checks',contract)


if __name__=='__main__':unittest.main()
