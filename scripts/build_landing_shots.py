"""The home page's four phone screens (assets/img/landing/*.png), cut from the App Store screenshot set.

    uv run --no-project --with pillow python3 scripts/build_landing_shots.py [SRC_DIR] [OUT_DIR]

SRC_DIR defaults to ../DangoChains/marketing/screenshots-appstore-v2/en-US, OUT_DIR to assets/img/landing.

The store set is captioned banners, made by DangoChains/scripts/compose_store_screenshots.py --size 1320x2868:
each raw 1320x2868 capture loses its empty 183 px status-bar band, is scaled to 1102x2241, gets 54 px rounded
corners and is pasted at (109, 627) under a caption. The home page's phone frames want the bare screen, so this
undoes that: crop the card, paint the banner pixels outside each rounded corner with the app background, put
the flat status band back (153 px at this scale; in the raw capture it is one colour, the app background) and
resize to 680 wide (680x1477, the iPhone 6.9" shape). It stops if the banner layout ever changes.
If raw captures are at hand (the ios-screenshots workflow artifact, kept 90 days), resizing those to 680 wide
gives the same picture.
"""
import math, os, sys
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "..", "DangoChains", "marketing", "screenshots-appstore-v2", "en-US")
OUT = sys.argv[2] if len(sys.argv) > 2 else os.path.join(ROOT, "assets", "img", "landing")
JOBS = [("1_1_game_screen.png", "hero-game.png"), ("2_3_home_screen.png", "feat-daily.png"),
        ("3_6_results_screen.png", "feat-results.png"), ("5_2_archive_screen.png", "feat-archive.png")]
X0, Y0, PW, PH, R = 109, 627, 1102, 2241, 54
BAND = round(183 * PH / (2868 - 183))  # 153
WIDTH = 680

def dark(c):  # the banner (90,89,78) and its shadowed shades; the app background sums to 741
    return sum(c) < 330

os.makedirs(OUT, exist_ok=True)
for src, dst in JOBS:
    im = Image.open(os.path.join(SRC, src)).convert("RGB")
    assert im.size == (1320, 2868), (src, im.size)
    card = im.crop((X0, Y0, X0 + PW, Y0 + PH))
    bg = card.getpixel((PW // 2, 4))
    assert not dark(bg), (src, "the card is not where it used to be")
    px = card.load()
    left_inside = 0
    for left in (True, False):
        for top in (True, False):
            ax = R if left else PW - R; ay = R if top else PH - R  # the corner arc's centre
            for y in (range(0, R) if top else range(PH - R, PH)):
                for x in (range(0, R) if left else range(PW - R, PW)):
                    d = math.hypot(x + 0.5 - ax, y + 0.5 - ay)
                    if d > R - 2:        # outside the rounded mask, plus a 2 px safety ring
                        px[x, y] = bg
                    elif d > R - 8 and dark(px[x, y]):
                        left_inside += 1
    edge = [px[x, y] for x in range(PW) for y in (0, PH - 1)] + [px[x, y] for y in range(PH) for x in (0, PW - 1)]
    assert not any(dark(c) for c in edge) and left_inside == 0, (src, "banner pixels left around the screen")
    full = Image.new("RGB", (PW, PH + BAND), bg)
    full.paste(card, (0, BAND))
    h = round(full.height * WIDTH / full.width)
    full.resize((WIDTH, h), Image.LANCZOS).save(os.path.join(OUT, dst), optimize=True)
    print(dst, (WIDTH, h))
