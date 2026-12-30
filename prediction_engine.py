"""Independent Poisson baseline for regulation-time football scores."""
from math import exp
from functools import lru_cache

MODEL = 'Poisson v1'
MIN_LEAGUE = 10
MIN_TEAM = 3
MARKETS = {
    '1x2': ('1X2', '', ('Home', 'Draw', 'Away')),
    'totals': ('Goals 2.5', '2.5', ('Over', 'Under')),
    'btts': ('BTTS', '', ('Yes', 'No')),
    'double': ('Double chance', '', ('1X', '12', 'X2')),
}


def goal_distribution(rate):
    values = [exp(-rate)]
    for n in range(1, 31):
        values.append(values[-1] * rate / n)
    total = sum(values)
    return [v / total for v in values]


def probabilities(home, away):
    h, a = goal_distribution(home), goal_distribution(away)
    win = sum(p * sum(a[:i]) for i, p in enumerate(h))
    draw = sum(p*q for p, q in zip(h, a))
    loss = sum(p * sum(h[:i]) for i, p in enumerate(a))
    under = sum(h[i] * sum(a[:3-i]) for i in range(3))
    both = (1-h[0]) * (1-a[0])
    return {'1x2': (win, draw, loss), 'totals': (1-under, under),
            'btts': (both, 1-both), 'double': (win+draw, win+loss, draw+loss)}


def forecast(history, home, away):
    # The query provides newest completed games first. Retain at most ten per team.
    def recent(team):
        return [(r['home_goals'], r['away_goals']) if team == r['home']
                else (r['away_goals'], r['home_goals']) for r in history
                if team in (r['home'], r['away'])][:10]

    hosts, visitors = recent(home), recent(away)
    sample = dict(league=len(history), home=len(hosts), away=len(visitors))
    if len(history) < MIN_LEAGUE or min(len(hosts),len(visitors)) < MIN_TEAM:
        return dict(sample=sample)
    home_avg = sum(r['home_goals'] for r in history) / len(history)
    away_avg = sum(r['away_goals'] for r in history) / len(history)
    mean = (home_avg + away_avg) / 2
    if not home_avg or not away_avg:
        return dict(sample=sample)

    def strength(games, column):
        # Five league-average matches shrink noisy short samples toward parity.
        return (sum(pair[column] for pair in games) + 5*mean) / ((len(games)+5)*mean)

    h = min(6, home_avg * strength(hosts,0) * strength(visitors,1))
    a = min(6, away_avg * strength(visitors,0) * strength(hosts,1))
    return dict(sample=sample, home_rate=h, away_rate=a, probabilities=probabilities(h,a))


def exact_score(model):
    # Independent goal counts make the joint mode the pair of marginal modes.
    home, away = (goal_distribution(model[k]) for k in ('home_rate', 'away_rate'))
    h, a = home.index(max(home)), away.index(max(away))
    return f'{h}–{a}', home[h] * away[a]


def compare(model, book):
    for code, (market, line, labels) in MARKETS.items():
        prices = book.get('markets',{}).get(code,{}).get(line,{})
        inverse = [1/float(prices[label]) for label in labels if label in prices]
        # Double chance outcomes overlap: each result belongs to exactly two.
        target = 2 if code == 'double' else 1
        adjusted = [target*v/sum(inverse) for v in inverse] if len(inverse)==len(labels) else []
        if any(v > 1 for v in adjusted):
            adjusted = []
        for i, (label, probability) in enumerate(zip(labels, model['probabilities'][code])):
            reference = adjusted[i] if adjusted else None
            yield dict(code=code, market=market, label=label, probability=probability,
                       odd=prices.get(label), reference=reference,
                       gap=(probability-reference)*100 if reference is not None else None)


def grade(pick, result):
    if not result or any(result[k]!=pick[k] for k in ('home','away','kickoff','competition')):
        return 'Review', '—'
    if result['code'] not in ('FT','NS','1H','HT','2H','LIVE'):
        return 'Review', '—'
    h, a = result['home_goals'], result['away_goals']
    if result['code'] != 'FT' or h is None or a is None:
        return 'Pending', '—'
    outcomes = {'score': [f'{h}–{a}'],
                '1x2': ['Home' if h>a else 'Away' if a>h else 'Draw'],
                'totals': ['Over' if h+a>2 else 'Under'],
                'btts': ['Yes' if h and a else 'No'],
                'double': ['1X','12'] if h>a else ['12','X2'] if a>h else ['1X','X2']}
    return ('Hit' if pick['label'] in outcomes[pick['code']] else 'Miss'), f'{h}–{a}'


@lru_cache(maxsize=1)
def _score_grid():
    return [(h/10, a/10, probabilities(h/10, a/10))
            for h in range(1, 51) for a in range(1, 51)]


def market_forecast(books):
    # Fit independent goal rates to margin-adjusted prices, averaging books.
    targets = {}
    for code in ('1x2', 'totals'):
        _, line, labels = MARKETS[code]
        samples = []
        for book in books:
            prices = book['markets'].get(code, {}).get(line, {})
            if all(k in prices for k in labels):
                weights = [1 / float(prices[k]) for k in labels]
                samples.append([v / sum(weights) for v in weights])
        if samples:
            targets[code] = [sum(col)/len(samples) for col in zip(*samples)]
    if '1x2' not in targets:
        return None

    def loss(row):
        return sum((x-y)**2 for code, target in targets.items()
                   for x,y in zip(row[2][code], target))

    h, a, _ = min(_score_grid(), key=loss)
    return dict(home_rate=h, away_rate=a, source='Market estimate')


def match_model(history, home, away, books, squad):
    model = forecast(history, home, away)
    if 'home_rate' not in model:
        market = market_forecast(books)
        if not market:
            return model
        model.update(market)
    model['form'] = {}
    for side, team in [('home',home), ('away',away)]:
        scores = [(g['home_goals'],g['away_goals']) if g['home']==team else
                  (g['away_goals'],g['home_goals']) for g in history
                  if team in (g['home'],g['away'])][:5]
        model['form'][side] = ' '.join('W' if a>b else 'L' if a<b else 'D' for a,b in scores)
    if squad:
        # A small, bounded heuristic: one rating point shifts goal rates by 5%.
        change = max(-.08, min(.08, (squad['home']['mean']-squad['away']['mean'])*.05))
        model['home_rate'] *= 1 + change
        model['away_rate'] *= 1 - change
        model['squad'] = squad
    model['probabilities'] = probabilities(model['home_rate'],model['away_rate'])
    return model


def match_options(pick):
    model = pick['model']
    probs = model.get('probabilities') or probabilities(model['home_rate'],model['away_rate'])
    labels = {'1x2': (pick['home_name'], 'Draw', pick['away_name']),
              'totals': ('Over 2.5','Under 2.5'), 'btts': ('Yes','No'),
              'double': ('1X','12','X2')}
    return {code: sorted(zip(names,probs[code]),key=lambda pair:-pair[1])
            for code,names in labels.items()}
