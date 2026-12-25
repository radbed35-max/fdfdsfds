"""Рисует картинки бота в assets/. Запуск: uv run python tools/make_images.py"""
import math
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H = 1280, 640
OUT = Path(__file__).resolve().parent.parent / "assets"
FONT = "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"


def font(size):
    return ImageFont.truetype(FONT, size)


def background(accent, seed):
    top, bottom = (12, 14, 34), tuple(int(c * .42) for c in accent)
    img = Image.new("RGB", (W, H))
    draw = ImageDraw.Draw(img)
    for y in range(H):
        k = (y / H) ** 1.4
        draw.line([(0, y), (W, y)], fill=tuple(int(a + (b - a) * k) for a, b in zip(top, bottom)))
    glow = Image.new("RGB", (W, H))
    ImageDraw.Draw(glow).ellipse([760, 60, 1220, 520], fill=tuple(int(c * .55) for c in accent))
    img = Image.blend(img, Image.composite(glow, img, glow.convert("L")).filter(
        ImageFilter.GaussianBlur(70)), .7)
    draw = ImageDraw.Draw(img)
    rnd = random.Random(seed)
    for _ in range(90):
        x, y, r = rnd.randrange(W), rnd.randrange(H), rnd.choice((1, 1, 1, 2, 3))
        draw.ellipse([x, y, x + r, y + r], fill=(215, 220, 255))
    return img


def rocket(d, x, y, a):
    d.polygon([(x - 45, y + 110), (x, y + 250), (x + 45, y + 110)], fill=(255, 150, 40))
    d.polygon([(x - 22, y + 110), (x, y + 195), (x + 22, y + 110)], fill=(255, 225, 90))
    d.polygon([(x - 70, y + 20), (x - 140, y + 130), (x - 60, y + 100)], fill=a)
    d.polygon([(x + 70, y + 20), (x + 140, y + 130), (x + 60, y + 100)], fill=a)
    d.ellipse([x - 78, y - 190, x + 78, y + 120], fill=(236, 240, 255))
    d.pieslice([x - 78, y - 190, x + 78, y + 120], 228, 312, fill=a)
    d.ellipse([x - 40, y - 70, x + 40, y + 10], fill=(40, 60, 120), outline=a, width=10)


def lot_cards(d, x, y, a):
    for i in range(3):
        top = y - 170 + i * 120
        left = x - 210 + i * 25
        d.rounded_rectangle([left, top, left + 380, top + 95], 20, fill=(34, 38, 72), outline=a, width=4)
        d.rounded_rectangle([left + 20, top + 20, left + 75, top + 75], 12, fill=a)
        d.rounded_rectangle([left + 100, top + 25, left + 260, top + 41], 8, fill=(200, 205, 235))
        d.rounded_rectangle([left + 100, top + 56, left + 210, top + 70], 7, fill=(110, 118, 160))
        d.polygon([(left + 310, top + 62), (left + 335, top + 28), (left + 360, top + 62)],
                  fill=(90, 230, 150))


def magnifier(d, x, y, a):
    lot_cards(d, x - 30, y, a)
    d.line([x + 90, y + 90, x + 180, y + 180], fill=(236, 240, 255), width=36)
    d.ellipse([x - 70, y - 70, x + 120, y + 120], outline=(236, 240, 255), width=24)


def gear(d, x, y, a):
    points = []
    for i in range(48):
        angle, r = i * math.tau / 48, 180 if i % 6 < 3 else 140
        points.append((x + r * math.cos(angle), y + r * math.sin(angle)))
    d.polygon(points, fill=a)
    d.ellipse([x - 65, y - 65, x + 65, y + 65], fill=(24, 26, 56))


def chart(d, x, y, a):
    for i, h in enumerate((90, 160, 120, 230, 300)):
        left = x - 210 + i * 88
        d.rounded_rectangle([left, y + 160 - h, left + 62, y + 160], 12, fill=a)
    d.line([x - 220, y + 175, x + 220, y + 175], fill=(236, 240, 255), width=8)


def check(d, x, y, a):
    d.ellipse([x - 170, y - 170, x + 170, y + 170], fill=a)
    d.line([(x - 85, y + 5), (x - 20, y + 70), (x + 95, y - 60)], fill="white", width=40, joint="curve")


def warning(d, x, y, a):
    d.polygon([(x, y - 180), (x + 200, y + 150), (x - 200, y + 150)], fill=a)
    d.rounded_rectangle([x - 20, y - 70, x + 20, y + 60], 18, fill=(30, 20, 40))
    d.ellipse([x - 24, y + 85, x + 24, y + 130], fill=(30, 20, 40))


def question(d, x, y, a):
    d.ellipse([x - 170, y - 170, x + 170, y + 170], outline=a, width=22)
    d.text((x, y), "?", font=font(230), fill=(236, 240, 255), anchor="mm")


SCENES = {
    "home": (rocket, (120, 90, 255), "AUTO BUMP", "Твои лоты всегда наверху"),
    "lots": (lot_cards, (40, 170, 255), "МОИ ЛОТЫ", "Включай, ищи, поднимай"),
    "card": (magnifier, (0, 200, 190), "КАРТОЧКА", "Лоты, цены и таймер"),
    "settings": (gear, (150, 120, 220), "НАСТРОЙКИ", "Ключ и уведомления"),
    "stats": (chart, (255, 170, 40), "ИСТОРИЯ", "Что и когда поднялось"),
    "success": (check, (40, 200, 120), "ПОДНЯТО", "Лоты снова в топе"),
    "error": (warning, (255, 90, 90), "ВНИМАНИЕ", "Нужна твоя помощь"),
    "help": (question, (230, 90, 200), "СПРАВКА", "Всё, что умеет бот"),
}


def main():
    OUT.mkdir(exist_ok=True)
    for seed, (name, (icon, accent, title, subtitle)) in enumerate(SCENES.items()):
        img = background(accent, seed)
        d = ImageDraw.Draw(img)
        icon(d, 980, 300, accent)
        d.text((80, 210), "FUNPAY", font=font(38), fill=accent)
        d.text((80, 260), title, font=font(92 if len(title) < 10 else 82), fill="white")
        d.text((82, 385), subtitle, font=font(36), fill=(190, 196, 230))
        d.rounded_rectangle([80, 450, 260, 460], 5, fill=accent)
        img.save(OUT / f"{name}.png", optimize=True)
    avatar = background((120, 90, 255), 42).crop((340, 0, 980, 640))
    rocket(ImageDraw.Draw(avatar), 320, 290, (120, 90, 255))
    avatar.resize((640, 640)).save(OUT / "avatar.png", optimize=True)


if __name__ == "__main__":
    main()
