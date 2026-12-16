"""Animated winner card (looping GIF) drawn locally with Pillow. Free, no external service."""
import math, random, io
from PIL import Image, ImageDraw, ImageFilter

S = 512
FRAMES = 30
DELAY = 80
GOLD = (233, 211, 158)
CREAM = (250, 245, 230)
ROSES = [(176, 24, 54), (200, 40, 70), (150, 18, 48), (222, 82, 104)]


def _bg():
    img = Image.new("RGB", (S, S))
    d = ImageDraw.Draw(img)
    c1, c2 = (20, 24, 56), (74, 30, 70)
    for y in range(S):
        f = y / S
        d.line([(0, y), (S, y)], fill=tuple(int(c1[i] + (c2[i] - c1[i]) * f) for i in range(3)))
    return img


def _frame(img, margin=14):
    d = ImageDraw.Draw(img)
    d.rectangle([margin, margin, S - margin, S - margin], outline=GOLD, width=3)
    d.rectangle([margin + 8, margin + 8, S - margin - 8, S - margin - 8], outline=GOLD, width=1)
    for x, y in [(margin, margin), (S - margin, margin), (margin, S - margin), (S - margin, S - margin)]:
        d.ellipse([x - 7, y - 7, x + 7, y + 7], fill=GOLD)


def _rose(size, color, rot):
    """A small top-down rose: layered petals with a spiral centre."""
    big = size * 3
    im = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    c = big / 2
    dark = tuple(int(v * .62) for v in color)
    light = tuple(min(255, int(v * 1.25) + 20) for v in color)
    for i, (r, col) in enumerate([(0.48, dark), (0.40, color), (0.32, light), (0.24, color), (0.16, dark), (0.08, light)]):
        for k in range(5):
            a = rot + k * 2 * math.pi / 5 + i * 0.6
            px, py = c + math.cos(a) * r * big * .42, c + math.sin(a) * r * big * .42
            pr = r * big * .55
            d.ellipse([px - pr, py - pr, px + pr, py + pr], fill=col, outline=dark)
    d.arc([c - big * .16, c - big * .16, c + big * .16, c + big * .16], 20, 300, fill=dark, width=max(2, big // 40))
    return im.resize((size, size), Image.LANCZOS)


def _petal(size, color, rot):
    im = Image.new("RGBA", (size * 2, size * 2), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse([size * .5, size * .2, size * 1.5, size * 1.8], fill=color)
    return im.rotate(math.degrees(rot), resample=Image.BICUBIC)


def _particles(seed=7):
    rnd = random.Random(seed)
    ps = []
    for i in range(26):
        rose = i % 3 == 0
        ps.append(dict(x=rnd.uniform(10, S - 10), y0=rnd.uniform(0, S), size=rnd.randint(30, 44) if rose else rnd.randint(11, 20),
                       color=rnd.choice(ROSES), lap=rnd.choice([1, 1, 2]), sway=rnd.uniform(8, 26), ph=rnd.uniform(0, 6.28),
                       spin=rnd.choice([-1, 1]) * rnd.choice([1, 2]), rose=rose, rot0=rnd.uniform(0, 6.28)))
    return ps


def _circle_avatar(av, d):
    av = av.convert("RGB").resize((d, d), Image.LANCZOS)
    mask = Image.new("L", (d, d), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, d - 1, d - 1], fill=255)
    out = Image.new("RGBA", (d, d), (0, 0, 0, 0))
    out.paste(av, (0, 0), mask)
    return out


def render_gif(name, title, subtitle, avatar, ar, font, text_w):
    """ar(text)->display string, font(name,size)->font, text_w(draw,text,font)->width."""
    base = _bg()
    _frame(base)
    parts = _particles()
    cache = {}
    frames = []
    d0 = ImageDraw.Draw(base)
    top = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    dt = ImageDraw.Draw(top)
    ytitle = 70
    if avatar is not None:
        D = 120
        av = _circle_avatar(avatar, D)
        base.paste(av, ((S - D) // 2, 62), av)
        d0.ellipse([(S - D) // 2 - 4, 58, (S + D) // 2 + 4, 62 + D + 4], outline=GOLD, width=4)
        ytitle = 200
    # name fitted into a frame
    size = 64
    while True:
        fn = font("Amiri-Bold.ttf", size)
        w = text_w(d0, ar(name), fn)
        if w <= 330 or size <= 26: break
        size -= 4
    box_w = max(w + 80, 260)
    cy = 290 if avatar is not None else 235
    x0, x1 = (S - box_w) / 2, (S + box_w) / 2
    ft = font("Amiri-Bold.ttf", 44)
    tt = ar(title)
    dt.text(((S - text_w(d0, tt, ft)) / 2, ytitle), tt, font=ft, fill=GOLD)
    # opaque name plate on the top layer: petals pass behind it, never over the name
    dt.rounded_rectangle([x0, cy - 10, x1, cy + size + 40], radius=18, outline=GOLD, width=3, fill=(40, 20, 56, 255))
    dt.rounded_rectangle([x0 + 7, cy - 3, x1 - 7, cy + size + 33], radius=14, outline=(190, 160, 100, 255), width=1)
    nm = ar(name)
    dt.text(((S - text_w(d0, nm, fn)) / 2, cy + 8), nm, font=fn, fill=CREAM)
    fs = font("Amiri-Regular.ttf", 34)
    st = ar(subtitle)
    dt.text(((S - text_w(d0, st, fs)) / 2, cy + size + 66), st, font=fs, fill=GOLD)
    for f in range(FRAMES):
        t = f / FRAMES
        fr = base.copy().convert("RGBA")
        for p in parts:
            y = (p["y0"] + S * t * p["lap"]) % (S + 60) - 40
            x = p["x"] + math.sin(2 * math.pi * t * p["lap"] + p["ph"]) * p["sway"]
            rot = p["rot0"] + 2 * math.pi * t * p["spin"]
            key = (p["rose"], p["size"], p["color"], round(rot, 2))
            if key not in cache:
                cache[key] = (_rose if p["rose"] else _petal)(p["size"], p["color"], rot)
            im = cache[key]
            px, py = int(x - im.width / 2), int(y - im.height / 2)
            if -im.width < px < S and -im.height < py < S:
                layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
                layer.paste(im, (px, py), im)
                fr.alpha_composite(layer)
        fr.alpha_composite(top)
        # shimmer line sweeps across the name frame
        sx = x0 - 40 + (box_w + 80) * t
        sh = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        ImageDraw.Draw(sh).polygon([(sx, cy - 10), (sx + 26, cy - 10), (sx + 6, cy + size + 40), (sx - 20, cy + size + 40)], fill=(255, 240, 200, 70))
        mask = Image.new("L", (S, S), 0)
        ImageDraw.Draw(mask).rounded_rectangle([x0, cy - 10, x1, cy + size + 40], radius=18, fill=255)
        sh.putalpha(Image.composite(sh.getchannel("A"), Image.new("L", (S, S), 0), mask))
        fr.alpha_composite(sh)
        frames.append(fr.convert("RGB"))
    buf = io.BytesIO()
    pal = frames[0].quantize(colors=128, method=Image.Quantize.MEDIANCUT)
    q = [f.quantize(palette=pal, dither=Image.Dither.NONE) for f in frames]
    q[0].save(buf, "GIF", save_all=True, append_images=q[1:], duration=DELAY, loop=0, optimize=False, disposal=1)
    return buf.getvalue()


def render_podium_gif(winners, winner_count, points, ar, font):
    """Equal-size portraits for one or two leaders; larger ties get a shared card."""
    from PIL import ImageOps
    dim = 560
    ink, light, pale = '#17263a', '#f8fbfa', '#bdd3d0'
    sea, sea_dark, mint = '#205154', '#173b40', '#95efd3'
    img = Image.new('RGB', (dim, dim), '#0e202b')
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((16, 16, 544, 544), radius=31, fill='#152e39', outline='#3e6267', width=2)
    draw.rounded_rectangle((34, 34, 526, 150), radius=22, fill=sea_dark)
    draw.line((57, 150, 503, 150), fill='#437b7c', width=1)

    def text(t, x, center_y, size, max_w, color, bold=True):
        while True:
            ft = font('Amiri-Bold.ttf' if bold else 'Amiri-Regular.ttf', size)
            shaped = ar(t)
            if draw.textlength(shaped, font=ft) <= max_w or size <= 23: break
            size -= 2
        while len(t) > 1 and draw.textlength(ar(t), font=ft) > max_w:
            t = t[:-2].rstrip() + '…'
        shaped = ar(t)
        left, top, right, bottom = draw.textbbox((0, 0), shaped, font=ft)
        draw.text((x - (left + right)/2, center_y - (top + bottom)/2), shaped, font=ft, fill=color)

    def portrait(cx, cy, size, avatar):
        r = size // 2
        x, y = cx-r, cy-r
        draw.rounded_rectangle((x-3,y-3,x+size+3,y+size+3),radius=28,fill=sea,outline=mint,width=2)
        if avatar is None:
            draw.ellipse((cx-r/2,cy-r/2,cx+r/2,cy+r/2),fill=mint)
            text('١',cx,cy+1,int(r*.72),int(r*.75),ink)
        else:
            crop = ImageOps.fit(avatar.convert('RGB'), (size, size), Image.Resampling.LANCZOS)
            mask = Image.new('L', (size, size))
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), radius=25, fill=255)
            img.paste(crop, (x, y), mask)

    text('نتائج مسابقة سراج', 280, 65, 30, 325, mint, bold=False)
    text('المركز الأول', 280, 115, 55, 390, light)
    if not winners:
        portrait(280, 260, 145, None)
        text(f'تعادل بين {winner_count} مشاركين', 280, 390, 43, 420, light)
    else:
        xs = [280] if len(winners) == 1 else [163, 397]
        size = 172 if len(winners) == 1 else 150
        if len(winners) == 2:
            for x in xs:
                draw.rounded_rectangle((x-107, 169, x+107, 408), radius=24, fill=sea_dark)
        for x, (name, avatar) in zip(xs, winners):
            portrait(x, 263, size, avatar)
            text(name, x, 395 if len(winners)==1 else 375, 54 if len(winners)==1 else 40,
                 440 if len(winners)==1 else 190, light)
        if winner_count > 1:
            text('المركز مشترك بالتعادل', 280, 432, 29, 390, pale, bold=False)
    draw.rounded_rectangle((90, 466, 470, 518), radius=16, fill=sea)
    score_line = f'{points} نقطة في المسابقة'
    text(score_line, 280, 492, 34, 330, mint)

    frames = []
    backdrop = img.quantize(colors=192, method=Image.Quantize.MEDIANCUT)
    for i in range(12):
        im = img.copy()
        sparkle = ImageDraw.Draw(im)
        for j, (x,y) in enumerate(((58,71),(502,71),(55,492),(505,492))):
            r = 2 + round(5 * (0.5 + 0.5 * math.cos((i + j*3) * math.tau / 12)))
            sparkle.polygon(((x,y-r),(x+2,y-2),(x+r,y),(x+2,y+2),
                             (x,y+r),(x-2,y+2),(x-r,y),(x-2,y-2)),fill=mint)
        frames.append(im.quantize(palette=backdrop, dither=Image.Dither.NONE))
    buf = io.BytesIO()
    frames[0].save(buf, 'GIF', append_images=frames[1:], save_all=True, duration=100,
                   loop=0, optimize=False, disposal=2)
    return buf.getvalue()
