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


def render_slip(record, picks, zone):
    # Bound memory for long fixture lists while preserving the full list.
    height = 288 + 288 * len(picks)
    scale = min(1, (22_000_000 / (1080 * height)) ** .5)
    def px(value):
        return round(value * scale)

    image = Image.new('RGB', (px(1080), px(height)), '#eef4f1')
    draw = ImageDraw.Draw(image)

    def text(x, y, value, size, color=INK, bold=False, width=980, anchor='lm'):
        face = font(max(1, px(size)), bold)
        value = ' '.join(str(value).split())[:160]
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
    for i, pick in enumerate(picks):
        y = 216 + i * 288
        draw.rounded_rectangle(tuple(map(px, (28,y,1052,y+268))), px(22), fill='white')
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
            options = match_options(pick)
            winner, chance = options['1x2'][0]
            text(56,y+169,f'1X2   {winner}  {chance:.0%}',28,GREEN,True,650)
            text(1020,y+169,f"Exact score  {pick['probability']:.1%}",24,MUTED,anchor='rm')
            for x,code,prefix in [(56,'totals',''),(395,'btts','BTTS '),(710,'double','DC ')]:
                label, prob = options[code][0]
                text(x,y+228,f'{prefix}{label}  {prob:.0%}',26,INK,True,305)
        else:
            text(56,y+169,f"{pick['market']}   ·   {pick['label']}   {pick['probability']:.1%}",30,GREEN,True)
            text(56,y+223,f"Odds   {pick.get('odd') or '—'}     {pick.get('book') or ''}",25,MUTED)
    text(48,height-43,'Full-time estimates only. Results are not guaranteed.',24,MUTED)
    buf = BytesIO()
    image.save(buf, format='PNG')
    buf.seek(0)
    return buf
