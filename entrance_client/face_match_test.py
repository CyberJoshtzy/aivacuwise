"""AiVacuwise: test face matching with photos instead of a live camera.

Uses the same rules as the entrance camera (recognize.py): the enrolled faces from the server,
MATCH_TOLERANCE and MATCH_MARGIN. Each photo gets an outcome for the confusion matrix
(TP, TN, FP, FN), and the accuracy, precision, recall, specificity and F1 score are printed.
Use it to choose MATCH_TOLERANCE, or to repeat Test 3 without the camera.

Put the photos in one folder per person (phone pictures are fine, one face per photo):

    test_photos/
        Ian Joshua Feruelo/        <- registered: folder name = full name on the website
            1.jpg  2.jpg ...
        unregistered Maria/        <- not registered: folder name starts with "unregistered"
            1.jpg ...

Run (on the laptop, with the server running and the venv active):

    python3 face_match_test.py test_photos               # uses MATCH_TOLERANCE from config.py
    python3 face_match_test.py test_photos --sweep       # compares tolerances 0.35 to 0.65
    python3 face_match_test.py test_photos --tolerance 0.45 --csv results.csv

No camera is needed. Nothing is written to the database (no check-ins).
"""

import argparse
import csv
import json
import os
import sys

import config
import requests

PHOTO_TYPES = (".jpg", ".jpeg", ".png", ".bmp", ".webp")
NOT_REGISTERED = "Not registered"
NO_FACE = "No face found"


# ---- Server: enrolled faces (same source as the entrance camera) ----
def load_enrolled():
    import numpy as np

    base = config.BACKEND_URL.rstrip("/")
    r = requests.post(
        base + "/login",
        data={"username": config.USERNAME, "password": config.PASSWORD},
        timeout=10,
    )
    if r.status_code != 200:
        sys.exit("Login failed (%s). Check USERNAME and PASSWORD in config.py." % r.status_code)
    headers = {"Authorization": "Bearer " + r.json()["access_token"]}
    r = requests.get(base + "/evacuees/enrolled_faces", headers=headers, timeout=20)
    if r.status_code != 200:
        sys.exit("Could not load enrolled faces (%s): %s" % (r.status_code, r.text[:200]))
    names, vecs = [], []
    for row in r.json() or []:
        vec = row.get("facial_embedding") or row.get("embedding") or row.get("encoding")
        if isinstance(vec, str):
            try:
                vec = json.loads(vec)
            except ValueError:
                vec = None
        name = row.get("full_name") or row.get("name") or "Evacuee #%s" % row.get("id")
        extra = row.get("embeddings") if isinstance(row.get("embeddings"), list) else []
        for v in extra or [vec]:  # one signature per photo when the server sends them
            if isinstance(v, list) and len(v) == 128:
                names.append(name)
                vecs.append(np.array(v, dtype=np.float64))
    return names, vecs


# ---- Matching and scoring (no camera, no server: easy to check by hand) ----
def norm(name):
    return " ".join(str(name).lower().split())


def decide(distances, names, tolerance, margin):
    """Same rule as recognize.py: the closest face must be within the tolerance and clearly
    closer than the next-closest enrolled person. Returns (name or NOT_REGISTERED, best, second)."""
    if not len(distances):
        return NOT_REGISTERED, None, None
    order = sorted(range(len(distances)), key=lambda k: distances[k])
    best = float(distances[order[0]])
    second = float(distances[order[1]]) if len(order) > 1 else None
    clear = second is None or second - best >= margin
    if best <= tolerance and clear:
        return names[order[0]], best, second
    return NOT_REGISTERED, best, second


def outcome(true_name, registered, predicted):
    """TP: right name. FN: registered person missed. FP: someone given a wrong name.
    TN: unregistered person correctly rejected."""
    if registered:
        if predicted in (NOT_REGISTERED, NO_FACE):
            return "FN"
        return "TP" if norm(predicted) == norm(true_name) else "FP"
    return "TN" if predicted in (NOT_REGISTERED, NO_FACE) else "FP"


def metrics(rows):
    c = {k: sum(1 for r in rows if r["outcome"] == k) for k in ("TP", "TN", "FP", "FN")}
    tp, tn, fp, fn = c["TP"], c["TN"], c["FP"], c["FN"]
    total = tp + tn + fp + fn

    def div(a, b):
        return a / b if b else 0.0

    precision, recall = div(tp, tp + fp), div(tp, tp + fn)
    c.update(
        total=total,
        accuracy=div(tp + tn, total),
        precision=precision,
        recall=recall,
        specificity=div(tn, tn + fp),
        f1=div(2 * precision * recall, precision + recall),
    )
    return c


# ---- Photos ----
def list_people(folder, enrolled_names):
    """Each sub-folder is one person. Returns [(folder name, true name, registered, [files])]."""
    known = {norm(n): n for n in enrolled_names}
    people = []
    for entry in sorted(os.listdir(folder)):
        path = os.path.join(folder, entry)
        if not os.path.isdir(path):
            continue
        files = [
            os.path.join(path, f)
            for f in sorted(os.listdir(path))
            if f.lower().endswith(PHOTO_TYPES)
        ]
        if not files:
            continue
        if norm(entry).startswith("unregistered"):
            people.append((entry, entry, False, files))
        elif norm(entry) in known:
            people.append((entry, known[norm(entry)], True, files))
        else:
            print(
                "WARNING: folder '%s' matches no enrolled name, so it is counted as NOT registered. "
                "Rename it to the exact full name, or start it with 'unregistered'." % entry
            )
            people.append((entry, entry, False, files))
    return people


def encode_photos(people):
    """Face signature of each photo (the largest face if there are several)."""
    import face_recognition

    encoded = []
    for _folder, true_name, registered, files in people:
        for f in files:
            img = face_recognition.load_image_file(f)
            locs = face_recognition.face_locations(img, number_of_times_to_upsample=1, model="hog")
            enc = None
            if locs:
                big = max(locs, key=lambda b: (b[2] - b[0]) * (b[1] - b[3]))
                enc = face_recognition.face_encodings(img, known_face_locations=[big])[0]
            encoded.append((f, true_name, registered, enc))
            print("  read %s: %s" % (f, "face found" if enc is not None else NO_FACE))
    return encoded


def score(encoded, names, vecs, tolerance, margin):
    import face_recognition

    rows = []
    for f, true_name, registered, enc in encoded:
        if enc is None:
            predicted, best, second = NO_FACE, None, None
        else:
            dist = face_recognition.face_distance(vecs, enc) if vecs else []
            closest = {}  # each person's closest signature (a person can have one per photo)
            for n, d in zip(names, dist):  # noqa: B905
                closest[n] = min(float(d), closest.get(n, float("inf")))
            people = list(closest)
            predicted, best, second = decide(
                [closest[n] for n in people], people, tolerance, margin
            )
        rows.append(
            {
                "photo": f,
                "true_person": true_name,
                "registered": "Y" if registered else "N",
                "system_result": predicted,
                "closest_distance": "" if best is None else round(best, 3),
                "second_distance": "" if second is None else round(second, 3),
                "outcome": outcome(true_name, registered, predicted),
            }
        )
    return rows


def pct(x):
    return "%.1f%%" % (x * 100)


def print_summary(m, tolerance, margin):
    print("\nTolerance %.2f, margin %.2f, %d photos" % (tolerance, margin, m["total"]))
    print("                      System: a name   System: Not registered")
    print("  Registered person   TP %-4d (FP*)    FN %-4d" % (m["TP"], m["FN"]))
    print("  Not registered      FP %-4d          TN %-4d" % (m["FP"], m["TN"]))
    print("  (*a registered person given someone else's name also counts as FP)")
    print(
        "  Accuracy %s  Precision %s  Recall %s  Specificity %s  F1 %s"
        % tuple(pct(m[k]) for k in ("accuracy", "precision", "recall", "specificity", "f1"))
    )


def main():
    ap = argparse.ArgumentParser(description="Test face matching with photos (no camera needed).")
    ap.add_argument("folder", help="folder with one sub-folder of photos per person")
    ap.add_argument("--tolerance", type=float, default=getattr(config, "MATCH_TOLERANCE", 0.5))
    ap.add_argument("--margin", type=float, default=getattr(config, "MATCH_MARGIN", 0.06))
    ap.add_argument("--sweep", action="store_true", help="compare tolerances from 0.35 to 0.65")
    ap.add_argument(
        "--csv", default="face_match_results.csv", help="where to save each photo's result"
    )
    a = ap.parse_args()

    names, vecs = load_enrolled()
    people_names = sorted(set(names))
    print(
        "Enrolled people on the server: %d (%s), %d face signatures"
        % (len(people_names), ", ".join(people_names) or "none", len(names))
    )
    if not names:
        sys.exit("No enrolled faces yet. Pre-register at least one person first.")
    people = list_people(a.folder, people_names)
    if not people:
        sys.exit("No photos found. Put them in one sub-folder per person inside %s." % a.folder)
    print("Reading %d photos..." % sum(len(p[3]) for p in people))
    encoded = encode_photos(people)

    if a.sweep:
        print("\nTolerance  TP  FN  FP  TN  Accuracy  Precision  Recall  Specificity")
        for t in [x / 100 for x in range(35, 66, 5)]:
            m = metrics(score(encoded, names, vecs, t, a.margin))
            print(
                "  %.2f    %3d %3d %3d %3d   %7s    %7s  %6s     %7s"
                % (
                    t,
                    m["TP"],
                    m["FN"],
                    m["FP"],
                    m["TN"],
                    pct(m["accuracy"]),
                    pct(m["precision"]),
                    pct(m["recall"]),
                    pct(m["specificity"]),
                )
            )
        print(
            "\nChoose the highest tolerance that still has FP = 0, then set MATCH_TOLERANCE in config.py."
        )

    rows = score(encoded, names, vecs, a.tolerance, a.margin)
    with open(a.csv, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print("\nEach photo's result was saved to %s (opens in Excel)." % a.csv)
    for r in rows:
        if r["outcome"] in ("FP", "FN"):
            print(
                "  %s  %s: %s -> %s (distance %s)"
                % (
                    r["outcome"],
                    r["photo"],
                    r["true_person"],
                    r["system_result"],
                    r["closest_distance"],
                )
            )
    print_summary(metrics(rows), a.tolerance, a.margin)


if __name__ == "__main__":
    main()
