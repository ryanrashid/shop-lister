"""Split a folder of card photos (dumped in shooting order) into one -card folder per card.

Shooting habit: FRONT, then BACK, then any close-ups (of the front or the back). Pokémon card backs all look the same
(dark navy border and swirls), so backs are found without AI. The photo just before each back is that card's
front; photos after the back belong to the same card until the next card's front.
"""
import shutil

from .config import CARD_BACK_SCORE, inbox
from .photos import own

try:  # iPhone .heic support if pillow-heif is installed
    from pillow_heif import register_heif_opener
    register_heif_opener()
except ImportError:
    pass


def back_score(path):
    """Share of the photo that is the dark navy of a Pokémon card back (its border and swirls).
    Measured on real photos: backs 0.025-0.10, fronts 0.000-0.001, even blue-art fronts (Jirachi,
    Water types), which fooled the earlier light-blue measure."""
    from PIL import Image, ImageOps
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((256, 256))
        hsv = list(im.convert("HSV").getdata())
    # PIL hue is 0-255: 145-175 is roughly 205-245 degrees; strongly saturated, not too bright
    navy = 0
    for hue, sat, val in hsv:
        if 145 <= hue <= 175 and sat >= 150 and 40 <= val <= 200:
            navy += 1
    return navy / max(len(hsv), 1)


def plan(folder):
    """-> (groups, scores, warnings). groups = [[front, back, close-ups...], ...] as Paths."""
    files = own(folder)
    scores = {f.name: back_score(f) for f in files}
    is_back = [scores[f.name] >= CARD_BACK_SCORE for f in files]
    warnings = []
    starts = []
    for i, back in enumerate(is_back):
        # a blue photo right after a back = a close-up of that back (wear on the back): same card
        if back and i > 0 and not is_back[i - 1]:
            starts.append(i - 1)
        elif back and i == 0:
            warnings.append(f"{files[0].name} looks like a back with no front before it")
    if not starts:
        return [], scores, warnings + ["no card backs found: is CARD_BACK_SCORE too high? (see scores)"]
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
    """Move each group into its own inbox folder, named after its front photo (IMG_2087-card):
    unique across shoots, so any number of dumps can go through the same folder."""
    made = []
    for g in groups:
        dest = inbox() / f"{g[0].stem}-card"
        n = 2
        while dest.exists():
            dest = inbox() / f"{g[0].stem}-{n}-card"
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
    print(f"card-back navy per photo (back if >= {CARD_BACK_SCORE}):")
    for name, sc in scores.items():
        print(f"  {name:24} {sc:.3f}{'  BACK' if sc >= CARD_BACK_SCORE else ''}")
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
