"""Split a folder of card photos (dumped in shooting order) into one -card folder per card.

Fixed pattern: every card is shot FRONT, then BACK, nothing else. Photos are sorted by name (shooting
order) and paired 1+2, 3+4, ...: the first of each pair is the front. Nothing is classified, so blue
fronts (Team Plasma) and other backs (World Championships decks) can't confuse it. Close-ups you take
later go straight into the card's folder by hand.

The card-back navy score is only a warning: if a pair's "front" looks more like a back than its "back"
does, a photo is probably missing or extra, which shifts every pair after it.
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
    """-> (groups, scores, warnings). groups = [[front, back], ...] as Paths, paired in name order."""
    files = own(folder)
    scores = {f.name: back_score(f) for f in files}
    if len(files) % 2:
        return [], scores, [f"{len(files)} photos: an odd number, so a front or back is missing or extra. "
                            "Nothing will be moved until it's even (every card = front + back)."]
    groups, warnings = [], []
    for i in range(0, len(files), 2):
        front, back = files[i], files[i + 1]
        groups.append([front, back])
        if scores[front.name] > scores[back.name] and scores[front.name] >= CARD_BACK_SCORE:
            warnings.append(f"card {i // 2 + 1}: {front.name} looks more like a card back than {back.name} does. "
                            "A photo may be missing or extra from here on (it shifts every pair after it)")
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
    """list.py split: print the pairs; with go=True, make the folders."""
    groups, scores, warnings = plan(folder)
    print("paired in name order: front, back (navy = card-back color score, only used for warnings)")
    for k, g in enumerate(groups, 1):
        print(f"card {k:2}: {g[0].name} (front, navy {scores[g[0].name]:.3f})  "
              f"{g[1].name} (back, navy {scores[g[1].name]:.3f})")
    for w in warnings:
        print(f"  ⚠ {w}")
    if not groups:
        return
    if not go:
        print(f"\n{len(groups)} cards. Nothing moved yet: run again with --go to make the folders.")
        return
    made = apply(folder, groups)
    print(f"\nMade {len(made)} folders in {inbox()} ({made[0].name} ...). Next: python list.py --limit 5")
