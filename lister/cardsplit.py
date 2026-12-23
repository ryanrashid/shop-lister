"""Split a folder of card photos (dumped in shooting order) into one -card folder per card.

Shooting habit: FRONT, then BACK, then any close-ups (of the front or the back). Pokémon card backs all look the same
(mostly deep blue), so backs are found without AI. The photo just before each back is that card's
front; photos after the back belong to the same card until the next card's front.
"""
import shutil

from .config import CARD_BACK_BLUE, inbox
from .photos import own

try:  # iPhone .heic support if pillow-heif is installed
    from pillow_heif import register_heif_opener
    register_heif_opener()
except ImportError:
    pass


def blue_share(path):
    """Share of the photo's middle that is the deep blue of a Pokémon card back (0..1)."""
    from PIL import Image, ImageOps
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((256, 256))
        w, h = im.size
        im = im.crop((int(w * .2), int(h * .2), int(w * .8), int(h * .8)))   # the card is usually centered
        hsv = list(im.convert("HSV").getdata())
    # PIL hue is 0-255: 135-175 is roughly 190-245 degrees (blue); needs some saturation and brightness
    blue = 0
    for hue, sat, val in hsv:
        if 135 <= hue <= 175 and sat >= 90 and val >= 40:
            blue += 1
    return blue / max(len(hsv), 1)


def plan(folder):
    """-> (groups, scores, warnings). groups = [[front, back, close-ups...], ...] as Paths."""
    files = own(folder)
    scores = {f.name: blue_share(f) for f in files}
    is_back = [scores[f.name] >= CARD_BACK_BLUE for f in files]
    warnings = []
    starts = []
    for i, back in enumerate(is_back):
        # a blue photo right after a back = a close-up of that back (wear on the back): same card
        if back and i > 0 and not is_back[i - 1]:
            starts.append(i - 1)
        elif back and i == 0:
            warnings.append(f"{files[0].name} looks like a back with no front before it")
    if not starts:
        return [], scores, warnings + ["no card backs found: is CARD_BACK_BLUE too high? (see scores)"]
    if starts[0] > 0:
        warnings.append("before the first card, not used: " + ", ".join(f.name for f in files[:starts[0]]))
    groups = []
    for k, s in enumerate(starts):
        end = starts[k + 1] if k + 1 < len(starts) else len(files)
        g = files[s:end]
        if len(g) > 6:
            warnings.append(f"card {k + 1} has {len(g)} photos: a missed back would merge two cards")
        groups.append(g)
    return groups, scores, warnings


def apply(folder, groups):
    """Move each group into its own inbox folder: <dump name>-01-card, -02-card, ..."""
    made = []
    for k, g in enumerate(groups, 1):
        dest = inbox() / f"{folder.name}-{k:02d}-card"
        n = 2
        while dest.exists():
            dest = inbox() / f"{folder.name}-{k:02d}-{n}-card"
            n += 1
        dest.mkdir(parents=True)
        for i, f in enumerate(g):
            # front.* tells list.py which photo to read, whatever order names sort in
            shutil.move(str(f), str(dest / (f"front{f.suffix.lower()}" if i == 0 else f.name)))
        made.append(dest)
    return made


def run(folder, go):
    """list.py split: print the grouping (and blue score per photo); with go=True, make the folders."""
    groups, scores, warnings = plan(folder)
    print(f"blue share per photo (back if >= {CARD_BACK_BLUE}):")
    for name, sc in scores.items():
        print(f"  {name:24} {sc:.2f}{'  BACK' if sc >= CARD_BACK_BLUE else ''}")
    print()
    for k, g in enumerate(groups, 1):
        print(f"card {k:2}: " + "  ".join(f.name + (" (front)" if i == 0 else " (back)" if i == 1 else "")
                                      for i, f in enumerate(g)))
    for w in warnings:
        print(f"  ⚠ {w}")
    if not groups:
        return
    if not go:
        print(f"\n{len(groups)} cards. Nothing moved yet: run again with --go to make the folders.")
        return
    made = apply(folder, groups)
    print(f"\nMade {len(made)} folders in {inbox()} ({made[0].name} ...). Next: python list.py --limit 5")
