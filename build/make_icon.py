"""Render the evil-cat logo (same shapes as the UI SVG) to build/strikemod.ico."""
import os
from PIL import Image, ImageDraw, ImageFilter

S = 1024; K = S / 64  # SVG viewBox is 64x64
HERE = os.path.dirname(os.path.abspath(__file__))

def q(p0, c, p1, n=24):
    return [((1-t)**2*p0[0] + 2*(1-t)*t*c[0] + t*t*p1[0], (1-t)**2*p0[1] + 2*(1-t)*t*c[1] + t*t*p1[1])
            for t in (i/n for i in range(1, n+1))]

def sc(pts, s=1.0, ox=0, oy=0):  # viewBox -> pixels, cat scaled inside tile
    return [((x*s + ox)*K, (y*s + oy)*K) for x, y in pts]

# tile: rounded square with the accent gradient
grad = Image.new("RGB", (S, S))
gd = ImageDraw.Draw(grad)
for i in range(2*S):
    t = i/(2*S); col = tuple(int(a + (b-a)*t) for a, b in zip((255, 59, 79), (255, 122, 69)))
    gd.line([(i, 0), (0, i)], fill=col)
mask = Image.new("L", (S, S)); ImageDraw.Draw(mask).rounded_rectangle([0, 0, S-1, S-1], radius=int(S*.22), fill=255)
img = Image.new("RGBA", (S, S)); img.paste(grad, mask=mask)

s, ox, oy = 0.78, 7.0, 8.5
head = [(9, 6), (25, 19)] + q((25, 19), (32, 16.5), (39, 19)) + [(55, 6), (54.5, 33)] + q((54.5, 33), (55, 55), (32, 57)) + q((32, 57), (9, 55), (9.5, 33))
eyeL = [(15, 28), (29.5, 34.5)] + q((29.5, 34.5), (28, 41.5), (21.5, 40.5)) + q((21.5, 40.5), (15, 39), (15, 28))
eyeR = [(64-x, y) for x, y in eyeL]
mouth = [(21, 46)] + q((21, 46), (32, 52), (43, 46))
fangs = [[(25, 47.6), (27, 53), (28.8, 48.8)], [(39, 47.6), (37, 53), (35.2, 48.8)]]

d = ImageDraw.Draw(img)
d.polygon(sc(head, s, ox, oy), fill=(11, 11, 15))
glow = Image.new("RGBA", (S, S)); gdr = ImageDraw.Draw(glow)
for e in (eyeL, eyeR): gdr.polygon(sc(e, s, ox, oy), fill=(255, 176, 46, 255))
img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(S/90)))
d = ImageDraw.Draw(img)
for e in (eyeL, eyeR): d.polygon(sc(e, s, ox, oy), fill=(255, 216, 74))
for cx in (23.5, 40.5):
    x, y = (cx*s + ox)*K, (36.2*s + oy)*K; rx, ry = 1.3*s*K, 3.4*s*K
    d.ellipse([x-rx, y-ry, x+rx, y+ry], fill=(11, 11, 15))
d.line(sc(mouth, s, ox, oy), fill=(255, 59, 79), width=int(2.4*s*K), joint="curve")
for f in fangs: d.polygon(sc(f, s, ox, oy), fill=(255, 255, 255))

img.save(os.path.join(HERE, "strikemod.ico"), sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
img.resize((256, 256), Image.LANCZOS).save(os.path.join(HERE, "icon_preview.png"))
print("ok")
