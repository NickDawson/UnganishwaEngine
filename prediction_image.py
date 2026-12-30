"""Render a private, phone-friendly prediction sheet from stored picks."""
from datetime import datetime
from functools import lru_cache
from io import BytesIO
from pathlib import Path

import reportlab
from PIL import Image, ImageDraw, ImageFont

from prediction_engine import match_options

INK, GREEN, MUTED = '#102e2a', '#006649', '#46645e'


@lru_cache(maxsize=64)
def font(size, bold):
    name = 'VeraBd.ttf' if bold else 'Vera.ttf'
    return ImageFont.truetype(str(Path(reportlab.__file__).parent / 'fonts' / name), size)


def market_rows(pick):
    home, away = pick['home_name'], pick['away_name']
    options = match_options(pick)
    winner, win = options['1x2'][0]
    result = {home: f'{home} (1)', away: f'{away} (2)', 'Draw': 'Draw (X)'}
    dc, chance = options['double'][0]
    double = {'1X': f'{home} or Draw (1X)', 'X2': f'{away} or Draw (X2)',
              '12': 'Either team wins (12)'}
    goals, total = options['totals'][0]
    goals += ' (3+ goals)' if goals.startswith('Over') else ' (0–2 goals)'
    both, btts = options['btts'][0]
    return [('Full Time Result (1X2)', result[winner], win),
            ('Double Chance', double[dc], chance),
            ('Total Goals', goals, total),
            ('Both Teams to Score', both, btts),
            ('Correct Score', pick['label'].replace('–', ':'), pick['probability'])]


def render_slip(record, picks, zone):
    # Bound memory for long fixture lists while preserving the full list.
    height = 410 + sum(522 if p['code']=='score' else 288 for p in picks)
    scale = min(1, (22_000_000 / (1080 * height)) ** .5)
    def px(value):
        return round(value * scale)

    image = Image.new('RGB', (px(1080), px(height)), '#eef4f1')
    draw = ImageDraw.Draw(image)

    def text(x, y, value, size, color=INK, bold=False, width=980, anchor='lm'):
        face = font(max(1, px(size)), bold)
        value = ' '.join(str(value).split())[:160]
        while size > 22 and face.getlength(value) > px(width):
            size -= 1
            face = font(max(1, px(size)), bold)
        if face.getlength(value) > px(width):
            while value and face.getlength(value + '…') > px(width):
                value = value[:-1]
            value += '…'
        draw.text((px(x), px(y)), value, fill=color, font=face, anchor=anchor)

    draw.rectangle((0, 0, image.width, px(191)), fill=INK)
    text(48, 49, 'UNGANISHWA    /    FOOTBALL', 25, '#aff0cd', True)
    text(1030, 49, 'PRIVATE', 21, '#aff0cd', True, anchor='rm')
    text(46, 124, 'Score Prediction', 56, 'white', True)
    text(1030, 126, datetime.fromisoformat(record['day']).strftime('%d %b %Y'), 33,
         'white', anchor='rm')
    text(48,230,'1 = Home team     ·     X = Draw     ·     2 = Away team',29,INK,True)
    text(48,273,'Read each market separately. The options can differ from the exact score.',24,MUTED)
    y = 312
    for pick in picks:
        step = 522 if pick['code']=='score' else 288
        draw.rounded_rectangle(tuple(map(px, (28,y,1052,y+step-20))), px(22), fill='white')
        kickoff = datetime.fromisoformat(pick['kickoff']).astimezone(zone)
        text(56,y+36,f"{kickoff:%H:%M} EAT   ·   {pick['league']}",25,MUTED,width=675)
        status = pick.get('status','Pending')
        if status in ('Hit','Miss'):
            text(1020,y+36,f"FT {pick['score']}   ·   {status}",25,INK,True,anchor='rm')
        elif status == 'Review':
            text(1020,y+36,'Review',24,MUTED,anchor='rm')
        else:
            text(1020,y+36,pick['model'].get('source','League results'),22,MUTED,width=280,anchor='rm')
        text(425,y+102,pick['home_name'],36,INK,True,370,'rm')
        text(655,y+102,pick['away_name'],36,INK,True,370)
        score = pick['code']=='score'
        text(540,y+100,pick['label'] if score else 'vs',55,GREEN,True,200,'mm')
        if score:
            draw.rectangle(tuple(map(px,(48,y+151,1032,y+204))), fill='#e5f3ed')
            for x,title,anchor in [(64,'MARKET','lm'),(449,'OPTION IN APP','lm'),(1014,'CHANCE','rm')]:
                text(x,y+177,title,23,GREEN,True,anchor=anchor)
            for n,(title,option,chance) in enumerate(market_rows(pick)):
                line = y+234+n*58
                if n:
                    draw.line(tuple(map(px,(58,line-29,1022,line-29))),fill='#dce7e2',width=max(1,px(2)))
                text(64,line,title,30,INK,False,365)
                text(449,line,option,30,GREEN,True,430)
                percent = f'{chance:.1%}' if n==4 else f'{chance:.0%}'
                text(1014,line,percent,30,INK,True,128,'rm')
        else:
            text(56,y+169,f"{pick['market']}   ·   {pick['label']}   {pick['probability']:.1%}",30,GREEN,True)
            text(56,y+223,f"Odds   {pick.get('odd') or '—'}     {pick.get('book') or ''}",25,MUTED)
        y += step
    text(48,height-54,'Full-time estimates only. Results are not guaranteed.',24,MUTED)
    buf = BytesIO()
    image.save(buf, format='PNG')
    buf.seek(0)
    return buf
