import unittest

from prediction_engine import compare, forecast, grade, probabilities


class PredictionTests(unittest.TestCase):
    def test_probability_mass_and_symmetry(self):
        for h,a in [(0.2,5),(1.3,1.3),(2,1),(6,6)]:
            probs = probabilities(h,a)
            for code,values in probs.items():
                self.assertAlmostEqual(sum(values),2 if code=='double' else 1)
                self.assertTrue(all(0<=p<=1 for p in values))
            self.assertAlmostEqual(probs['1x2'][0],probabilities(a,h)['1x2'][2])
            self.assertAlmostEqual(probs['double'][0],sum(probs['1x2'][:2]))
        self.assertNotIn('probabilities',forecast([],1,2))

    def test_adjusted_prices(self):
        model = dict(probabilities=probabilities(1.2,0.9))
        book = {'markets':{'double':{'':{'1X':'1.40','12':'1.40','X2':'1.40'}},
                            '1x2':{'':{'Home':'1.3'}},'btts':{'':{'Yes':'1.8','No':'1.8'}}}}
        rows = list(compare(model,book))
        self.assertIsNone(rows[0]['gap'])
        self.assertAlmostEqual(rows[-1]['reference'],2/3)
        self.assertAlmostEqual(rows[5]['reference'],0.5)

    def test_grading(self):
        result = dict(home='a',away='b',competition='c',kickoff='d',code='FT',home_goals=2,away_goals=0)
        for code, label in [('1x2','Home'),('totals','Under'),('btts','No'),('double','1X'),('double','12')]:
            pick = dict(result,code=code,label=label)
            self.assertEqual(grade(pick,result)[0],'Hit')
            self.assertEqual(grade(pick,dict(result,code='PEN'))[0],'Review')
            self.assertEqual(grade(pick,dict(result,code='2H'))[0],'Pending')
            self.assertEqual(grade(pick,dict(result,home='z'))[0],'Review')
