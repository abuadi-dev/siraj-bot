"""Locally authored clues: simple shapes and synthesized tones, no fetched media."""
from io import BytesIO
import math
import struct
import wave


def image_clue(kind):
    from PIL import Image, ImageDraw
    image = Image.new('RGB', (512,512), '#0d223e')
    d = ImageDraw.Draw(image)
    d.rounded_rectangle((22,22,490,490), radius=36, outline='#77accf', width=4)
    if kind == 'triangle':
        d.polygon([(256,100),(102,390),(410,390)], fill='#f6ba56', outline='#fff1ce', width=5)
    elif kind == 'square':
        d.rounded_rectangle((131,131,381,381), radius=6, fill='#69bea4', outline='#daf9ef', width=5)
    elif kind == 'circles':
        for x,y in ((160,170),(345,170),(256,335)):
            d.ellipse((x-62,y-62,x+62,y+62),fill='#d47c8e',outline='#ffedef',width=4)
    else:
        raise ValueError('unknown image clue')
    b = BytesIO(); image.save(b,'PNG'); return b.getvalue()


def audio_clue(frequencies):
    rate = 12000
    data = bytearray()
    for hz in frequencies:
        for i in range(int(rate*.27)):
            fade = min(1.0, i/180, (int(rate*.27)-1-i)/180)
            val = int(7500 * fade * math.sin(2*math.pi*hz*i/rate))
            data.extend(struct.pack('<h',val))
        data.extend(b'\0' * 2 * int(rate*.16))
    b = BytesIO()
    with wave.open(b,'wb') as sample:
        sample.setparams((1,2,rate,0,'NONE','not compressed'))
        sample.writeframes(data)
    return b.getvalue()


PICTURES = (
    ('triangle','كم ضلع في الشكل اللي شايفينه؟',['3','4','5','6'],0),
    ('square','شو اسم الشكل اللي بالصورة؟',['مربع','مثلث','دائرة','خماسي'],0),
    ('circles','كم دائرة واضحة جوّا الإطار؟',['2','3','4','5'],1),
)
AUDIO = (
    ((440,440),'كم نغمة سمعت؟',['1','2','3','4'],1),
    ((440,440,440),'كم نغمة سمعت؟',['1','2','3','4'],2),
    ((440,550,660),'كيف تغيّر ارتفاع النغمة من أول المقطع لآخره؟',['عليت','نزلت','ظلّت نفسها','ما كان فيه صوت'],0),
    ((660,550,440),'كيف تغيّر ارتفاع النغمة من أول المقطع لآخره؟',['عليت','نزلت','ظلّت نفسها','ما كان فيه صوت'],1),
)
