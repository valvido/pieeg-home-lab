"""
The bodies in the dashboard's ECG placement tab (apps/web, #/ecg/placement): a woman with smaller
breasts, a woman with larger breasts and a man, each with the ten stickers of the Mason-Likar
placement, rendered like the head in FIG. 04 from four sides. The page lays its labels over the
images, so this also writes where every sticker is in every image.

    python make_placement_ecg.py        # about four minutes

Reads data/torso_<body>.npz and data/torso_electrodes.json (extract_reference_data.torso_models).
Writes apps/web/src/projects/ecg/placement/: <body>/<view>.webp and views.json.
Needs numpy, scipy, numba and pillow.
"""

import io
import json
from pathlib import Path

import numpy as np

import render3d as R3

DATA = Path(__file__).resolve().parent / "data"
OUT = Path(__file__).resolve().parents[2] / "apps/web/src/projects/ecg/placement"
ELECTRODES = json.loads((DATA / "torso_electrodes.json").read_text())
PX_PER_MM = 4.0
FIT_SCALE = 0.2      # screen px per image px when the page shows the whole body
LABEL_HALF = (17.0, 11.0)   # half the width and height of a label on screen, px
LABEL_GAP = 5.0             # px between a sticker and its label

# One color per kind of input, as in the figures: reference, bias, limb channels, chest channels.
# apps/web/src/projects/ecg/PlacementPage.tsx uses the same four.
COLORS = {"ref": "#22d3ff", "bias": "#c792ff", "limb": "#6d6dff", "chest": "#ff7a6b"}
KIND = {"RA": "ref", "RL": "bias", "LA": "limb", "LL": "limb"}
VIEWS = [("right-front", R3.Camera.orbit(135, 0)), ("front", R3.FRONT),
         ("left-front", R3.Camera.orbit(45, 0)), ("left", R3.LEFT)]

R3.material("cut", "#c9c0ae", 0.80, 0.0, 10, 0.6, emit=0.35)
for _kind, _color in COLORS.items():
    R3.material("rim_" + _kind, _color, 0.6, 0.0, 8, 0.7, emit=0.55)


def scene(body):
    d = np.load(DATA / f"torso_{body}.npz")
    V, F, cap = d["V"].astype(float), d["F"].astype(np.int64), d["cap"]
    skin = R3.Skin(V, F[~cap])
    sc = R3.Scene().add(V, F[~cap], "skin", smooth=True).add(V, F[cap], "cut")
    spots = {}
    for name, p in ELECTRODES["bodies"][body]["electrodes"].items():
        Vs, Fs, Ms, c, n = R3.sticker_mesh(skin, np.array(p), "rim_" + KIND.get(name, "chest"))
        sc.add(Vs, Fs, Ms)
        spots[name] = (c, n)
    return sc, spots


def webp(render):
    from PIL import Image
    im = Image.open(io.BytesIO(render.png()))
    buf = io.BytesIO()
    im.save(buf, "WEBP", quality=90, method=6)
    return buf.getvalue(), im.width, im.height


def label_directions(xy):
    """Where each label goes, seen from its sticker. The page keeps a label the same size on screen
    at every zoom, so the tightest case is the whole body in view (FIT_SCALE): there, out of 16
    directions, each label takes the one that covers no other sticker and no other label. Among
    equals it prefers pointing away from the stickers around it."""
    names = list(xy)
    P = np.array([xy[n] for n in names]) * FIT_SCALE
    r = R3.STICKER_R * PX_PER_MM * FIT_SCALE
    half = np.array(LABEL_HALF)
    dirs = [np.array([np.cos(a), np.sin(a)]) for a in np.linspace(0, 2 * np.pi, 16, endpoint=False)]

    def center(i, d):       # the page puts it there too (PlacementPage.tsx)
        return P[i] + d * (r + LABEL_GAP + np.abs(d) @ half)

    def overlap(c, c2, half2):
        return np.prod(np.clip(half + half2 - np.abs(c - c2), 0, None))

    away = []
    for i in range(len(P)):
        v = sum(((P[i] - q) / max((P[i] - q) @ (P[i] - q), 1e-9) for j, q in enumerate(P) if j != i), np.zeros(2))
        n = np.linalg.norm(v)
        away.append(v / n if n > 1e-9 else np.array([0.0, -1.0]))
    choice = [min(dirs, key=lambda d, i=i: -(d @ away[i])) for i in range(len(P))]
    for _ in range(6):
        for i in range(len(P)):
            def cost(d):
                c = center(i, d)
                hit = sum(overlap(c, P[j], np.array([r + 2, r + 2])) for j in range(len(P)) if j != i)
                hit += sum(overlap(c, center(j, choice[j]), half) for j in range(len(P)) if j != i)
                return hit - 0.5 * (d @ away[i]) - 0.2 * (d @ [0, -1])
            choice[i] = min(dirs, key=cost)
    return dict(zip(names, choice))


def render_body(body):
    (OUT / body).mkdir(parents=True, exist_ok=True)
    sc, spots = scene(body)
    views = []
    for name, cam in VIEWS:
        r = R3.Render(sc, cam, PX_PER_MM, 0, 0, ss=2).move_to(0, 0)
        data, w, h = webp(r)
        (OUT / body / f"{name}.webp").write_bytes(data)
        seen = {}
        for e, (c, n) in spots.items():
            top = c + n * (R3.FOAM_T + R3.STUD_H + 1.0)          # just above the snap stud
            if n @ -cam.d > 0.1 and r.visible(top[None])[0]:
                seen[e] = r.to_svg(c[None])[0]
        dirs = label_directions(seen)
        views.append({"id": name, "width": w, "height": h,
                      "electrodes": {e: {"x": round(float(p[0]), 1), "y": round(float(p[1]), 1),
                                         "facing": round(float(spots[e][1] @ -cam.d), 2),
                                         "label": [round(float(v), 3) for v in dirs[e]]}
                                     for e, p in seen.items()}})
        print(f"{body} {name}: {w} x {h} px, {len(data) // 1024} kB, shows {' '.join(seen)}")
    return {"id": body, "views": views}


def main():
    bodies = [render_body(body) for body in ELECTRODES["bodies"]]
    (OUT / "views.json").write_text(json.dumps(
        {"pxPerMm": PX_PER_MM, "stickerMm": 2 * R3.STICKER_R,
         "labelHalf": LABEL_HALF, "labelGap": LABEL_GAP, "bodies": bodies}, indent=1) + "\n")


if __name__ == "__main__":
    main()
