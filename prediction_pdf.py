"""A4 prediction slips. Prices and forecasts are frozen, results are read at export."""
from datetime import datetime
from io import BytesIO
import os
from pathlib import Path

from prediction_engine import match_options

import reportlab
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

for face, file in [('Slip','Vera.ttf'),('SlipBold','VeraBd.ttf')]:
    path = Path(reportlab.__file__).parent / 'fonts'/file
    pdfmetrics.registerFont(TTFont(face,os.environ.get('SPORTS_PDF_'+face.upper(), str(path))))

INK, GREEN, GRAY = '#142e29','#0b513c','#516760'


def render_slip(record,picks,zone,*,sample=False):
    buf = BytesIO()
    page = canvas.Canvas(buf,pagesize=A4)
    page.setTitle('Unganishwa | Prediction slip ' + record['day'])
    width,height = A4

    def text(x,y,value,size=9,bold=False,color=INK,limit=530):
        font = 'SlipBold' if bold else 'Slip'
        value = ' '.join(str(value).split())
        if pdfmetrics.stringWidth(value,font,size)>limit:
            while value and pdfmetrics.stringWidth(value+'…',font,size)>limit:
                value=value[:-1]
            value+='…'
        page.setFillColor(HexColor(color))
        page.setFont(font,size)
        page.drawString(x,height-y,value)

    def block(x,y,w,h,color):
        page.setFillColor(HexColor(color))
        page.rect(x,height-y-h,w,h,fill=1,stroke=0)

    def local(value,fmt='%d %b %Y, %H:%M'):
        return datetime.fromisoformat(value).astimezone(zone).strftime(fmt)

    exported = datetime.now(zone).strftime('%d %b %Y, %H:%M')
    scores = all(p.get('code') == 'score' for p in picks)
    pages = (len(picks)+5)//6
    summary = '     '.join(f"{sum(p['status']==state for p in picks)} {state.lower()}"
                           for state in ('Hit','Miss','Pending','Review'))
    for index in range(pages):
        block(0,0,width,112,GREEN)
        text(32,30,'Unganishwa   /   SPORTS INTELLIGENCE',10,True,'#daecd9')
        text(32,67,'Score Prediction' if scores else 'Prediction slip',25,True,'#ffffff')
        text(32,94,record['day'] if scores else f"{record['day']}    •    {record['model']}    •    Saved {local(record['created'])} EAT",9,False,'#ffffff')
        text(392,30,'SAMPLE  /  FICTIONAL' if sample else 'PRIVATE  /  ADMIN',10,True,'#ffe2a3')
        if not scores:
            text(32,138,f"{len(picks)} {'selection' if len(picks)==1 else 'selections'}",11,True)
            text(165,138,summary,10,False,GREEN)
        block(30,155,width-60,24,'#e5eee9')
        columns = [(38,'MATCH  /  EAT'),(237,'PICK'),(357,'MODEL'),(418,'MARKET'),(505,'RESULT')]
        if scores:
            columns = [(38,'HOME'),(260,'PREDICTION'),(349,'AWAY')]
        for x,title in columns:
            text(x,171,title,8,True,GREEN)
        for j,p in enumerate(picks[index*6:index*6+6]):
            y = 180+89*j
            if j%2:
                block(30,y,width-60,88,'#f5f8f6')
            if scores:
                text(38,y+20,local(p['kickoff'],'%H:%M')+' EAT   ·   '+p['league'],9,False,GRAY,510)
                text(38,y+50,p['home_name'],11,True,INK,211)
                text(270,y+51,p['label'],16,True,GREEN)
                text(349,y+50,p['away_name'],11,True,INK,207)
                if p.get('model',{}).get('home_rate') is not None:
                    options = match_options(p)
                    winner, chance = options['1x2'][0]
                    text(38,y+66,f'1X2   {winner} {chance:.0%}',8,True,GREEN,202)
                    parts = []
                    for code, prefix in [('totals',''),('btts','BTTS '),('double','DC ')]:
                        name, chance = options[code][0]
                        parts.append(f'{prefix}{name} {chance:.0%}')
                    text(247,y+66,'    '.join(parts),8,False,INK,300)
                    source = p['model'].get('source','League results')
                    text(38,y+80,source + (' + starter ratings' if p['model'].get('squad') else ' · No lineup ratings'),7,False,GRAY)
                if p['status'] in ('Hit','Miss'):
                    text(480,y+80,'FT   '+p['score'],8,False,GRAY)
                continue
            text(38,y+17,local(p['kickoff'],'%H:%M')+'   '+p['league'],8,False,GRAY,192)
            text(38,y+36,p['home_name'],10,True,INK,192)
            text(38,y+52,p['away_name'],10,True,INK,192)
            text(237,y+17,p['market'],9,False,GRAY,112)
            text(237,y+37,p['label'],11,True,GREEN)
            text(357,y+37,f"{p['probability']:.1%}",10,True)
            text(418,y+37,f"{p['reference']:.1%}" if p['reference'] is not None else '—',10,True)
            text(418,y+53,f"{p['gap']:+.1f} pp" if p['gap'] is not None else '—',8,False,GRAY)
            text(505,y+37,p['status'],9,True,{'Hit':GREEN,'Miss':'#a0392b'}.get(p['status'],GRAY))
            text(505,y+53,p['score'],9)
            quote = p.get('quoted') or p.get('odds_time')
            source = (f"{p['book']}    •    Odds {p['odd']}    •    {local(quote)} EAT"
                      if p.get('odd') and quote else 'No price saved for this selection')
            text(38,y+74,source,8,False,GRAY,510)
            block(30,y+88,width-60,.65,'#d5e2dd')
        block(30,727,width-60,1,GREEN)
        if scores:
            text(32,752,'Predicted full-time scores are estimates.',9,False,GRAY)
        else:
            text(32,747,'Reading the slip',10,True,GREEN)
            text(32,764,'Market = margin-adjusted probability. Gap = model minus market in percentage points (pp).',8.5)
            text(32,779,'Only full-time scores are graded. Review means a changed or unresolved match. Estimates can be wrong.',8.5)
        text(32,808,f"Exported {exported} EAT    /    {record['id'][:8]}",8,False,GRAY)
        text(493,808,f'{index+1} / {pages}',8,True,GREEN)
        page.showPage()
    page.save()
    buf.seek(0)
    return buf
