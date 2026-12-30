import unittest

from prediction_engine import exact_score, compare, forecast, grade, probabilities


class PredictionTests(unittest.TestCase):
    def test_exact_score(self):
        label, probability = exact_score(dict(home_rate=2.8, away_rate=1.7))
        self.assertEqual(label, '2–1')
        self.assertTrue(0 < probability < 1)
        match = dict(home=1,away=2,competition=3,kickoff='18:00')
        pick = dict(match,code='score',label=label)
        result = dict(match,code='FT',home_goals=2,away_goals=1)
        self.assertEqual(grade(pick,result),('Hit','2–1'))
        self.assertEqual(grade(pick,dict(result,home_goals=3)),('Miss','3–1'))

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

class MatchTests(unittest.TestCase):
    def test_lineup_and_markets(self):
        from football_squads import starter_form
        from prediction_engine import match_model, match_options
        lineup = [dict(team=dict(id=1),startXI=[dict(player=dict(id=i)) for i in range(11)])]
        players = [dict(team=dict(id=1),players=[dict(player=dict(id=i),
                    statistics=[dict(games=dict(rating='7.5'))]) for i in range(6)])]
        form = starter_form(lineup,'1',players)
        self.assertEqual(form,dict(mean=7.5,count=6))
        players[0]['players'].pop()
        self.assertIsNone(starter_form(lineup,'1',players))
        history = [dict(home=1,away=2,home_goals=2,away_goals=1)]*12
        base = match_model(history,1,2,[],None)
        model = match_model(history,1,2,[],dict(home=form,away=dict(mean=6.5,count=7)))
        self.assertGreater(model['home_rate'],base['home_rate'])
        self.assertEqual(model['form']['home'],'W W W W W')
        options = match_options(dict(model=model,home_name='A',away_name='B'))
        self.assertEqual(options['1x2'][0][0],'A')
        for code, pairs in options.items():
            self.assertAlmostEqual(sum(value for _,value in pairs),2 if code=='double' else 1)

class ImageMarketTests(unittest.TestCase):
    def test_app_options(self):
        from prediction_image import market_rows
        for i, winner, double in [(0,'A (1)','A or Draw (1X)'),(1,'Draw (X)','Either team wins (12)'),(2,'B (2)','B or Draw (X2)')]:
            values = [.1,.1,.1]
            values[i] = .8
            probs = {'1x2':values,'double':values,'totals':[.3,.7],'btts':[.4,.6]}
            pick = dict(home_name='A',away_name='B',model=dict(probabilities=probs),
                        label='0–1',probability=.12)
            self.assertEqual([row[1] for row in market_rows(pick)],
                             [winner,double,'Under 2.5 (0–2 goals)','No','0:1'])
