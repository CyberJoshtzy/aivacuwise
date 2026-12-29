"""AiVacuwise entrance camera: recognizes registered evacuees walking past and checks them in.

face_recognition (dlib) with MATCH_TOLERANCE, MATCH_MARGIN and CONFIRM_FRAMES from config.py,
a cooldown per person, and enrolled faces reloaded every minute. If a recognized person is already
checked in at a different center, a transfer is recorded instead of a plain check-in.

For speed and accuracy: the webcam is read in its own thread (smooth TV picture), the face work
runs in a helper process, faces are found in a smaller copy but read from the full picture, and
dim pictures are brightened (CLAHE) before matching.

Run:  ~/aivacuwise/venv/bin/python recognize.py      Stop: press q in the window, or Ctrl+C.
"""

import json
import os
import sys
import time

import config
import cv2
import face_recognition
import numpy as np
import requests

# The background service (aivacuwise-entrance-camera) has no screen, so it runs without the preview window.
if os.environ.get("AIVACUWISE_HEADLESS") == "1":
    config.SHOW_PREVIEW = False


class Backend:
    def __init__(self):
        self.base = config.BACKEND_URL.rstrip("/")
        self.token = None

    def login(self):
        r = requests.post(
            self.base + "/login",
            data={"username": config.USERNAME, "password": config.PASSWORD},
            timeout=10,
        )
        if r.status_code != 200:
            sys.exit("Login failed (%s). Check USERNAME and PASSWORD in config.py." % r.status_code)
        self.token = r.json()["access_token"]

    def call(self, method, path, **kw):
        for attempt in (1, 2):
            headers = {"Authorization": "Bearer " + (self.token or "")}
            r = requests.request(method, self.base + path, headers=headers, timeout=10, **kw)
            if r.status_code == 401 and attempt == 1:
                self.login()  # token expired after 8 hours: sign in again and retry once
                continue
            return r


def pick(d, *keys):
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return None


def parse_faces(rows):
    """Reads GET /evacuees/enrolled_faces without assuming exact field names."""
    ids, names, vecs = [], [], []
    for row in rows or []:
        eid = pick(row, "evacuee_id", "id")
        name = pick(row, "full_name", "name") or ("Evacuee #%s" % eid)
        if row.get("guest") and row.get("home_barangay"):  # registered in another barangay
            name = "%s (%s)" % (name, row["home_barangay"])
        vec = pick(row, "facial_embedding", "embedding", "encoding")
        if vec is None:
            vec = next((v for v in row.values() if isinstance(v, list) and len(v) == 128), None)
        if isinstance(vec, str):
            try:
                vec = json.loads(vec)
            except ValueError:
                vec = None
        if eid is None or not isinstance(vec, list) or len(vec) != 128:
            continue
        # Newer servers also send one signature per pre-registration photo (left, front, right).
        # Each one is kept, so a side-angle walk-by is compared with that person's side photo.
        extra = row.get("embeddings") if isinstance(row.get("embeddings"), list) else []
        for v in extra or [vec]:
            if isinstance(v, list) and len(v) == 128:
                ids.append(int(eid))
                names.append(name)
                vecs.append(np.array(v, dtype=np.float64))
    return ids, names, vecs


class Stream:
    """Shares the newest camera picture (with face boxes and names) for the TV Mode page.

    GET http://<pi>:STREAM_PORT/stream.mjpg   live picture (MJPEG)
    GET http://<pi>:STREAM_PORT/health        {"ok": true}
    """

    def __init__(self, port):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        self.port = port
        self.jpeg = None
        self.count = 0
        self.cond = threading.Condition()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                path = self.path.split("?")[0]
                if path == "/health":
                    body = b'{"ok": true}'
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if path != "/stream.mjpg":
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                seen = 0
                try:
                    while True:
                        with outer.cond:
                            outer.cond.wait_for(lambda: outer.count > seen, timeout=5)
                            seen, data = outer.count, outer.jpeg
                        if data:
                            self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\n")
                            self.wfile.write(b"Content-Length: %d\r\n\r\n" % len(data))
                            self.wfile.write(data + b"\r\n")
                except (BrokenPipeError, ConnectionResetError):
                    pass  # the TV page was closed

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.last = 0.0

    def push(self, frame):
        now = time.time()
        if now - self.last < 0.066:  # about 15 pictures per second keeps the TV smooth
            return
        self.last = now
        h, w = frame.shape[:2]
        sw = int(getattr(config, "STREAM_WIDTH", 960))
        if w > sw:
            frame = cv2.resize(frame, (sw, int(h * sw / w)))
        q = int(getattr(config, "STREAM_QUALITY", 80))
        ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), q])
        if ok:
            with self.cond:
                self.jpeg = buf.tobytes()
                self.count += 1
                self.cond.notify_all()


class Grabber:
    """Reads the webcam in its own thread, so the TV picture stays smooth (about 10 to 15
    pictures per second) while face recognition works on the newest frame in the main loop.
    The newest boxes and names from recognition are drawn on every picture sent to the TV."""

    def __init__(self, cam, stream):
        import threading

        self.cam, self.stream = cam, stream
        self.lock = threading.Lock()
        self.frame, self.t, self.seq = None, 0.0, 0
        self.marks, self.marks_t = [], 0.0  # [(box (top, right, bottom, left), text, color)]
        self.view = None  # newest picture with boxes, for the preview window
        self.running = True
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        try:
            self._loop()
        except Exception as exc:  # noqa: BLE001  (keep the reason in the service log)
            print("Camera reading stopped: %s" % exc)

    def _loop(self):
        last_show = 0.0
        while self.running:
            ok, frame = self.cam.read()
            if not ok:
                time.sleep(0.02)
                continue
            now = time.time()
            with self.lock:
                self.frame, self.t, self.seq = frame, now, self.seq + 1
                marks = self.marks if now - self.marks_t < 1.5 else []  # old boxes fade out
            if now - last_show >= 0.066:  # about 15 pictures per second for the TV and window
                last_show = now
                view = frame.copy()
                draw_marks(view, marks)
                self.view = view
                if self.stream:
                    self.stream.push(view)

    def latest(self):
        with self.lock:
            return self.seq, self.frame, self.t

    def set_marks(self, marks):
        with self.lock:
            self.marks, self.marks_t = marks, time.time()


def draw_marks(frame, marks):
    """Face boxes with a name tag, sized for the picture's width."""
    big = max(1.0, frame.shape[1] / 1280)
    for (t, r, b, l), text, color in marks:  # noqa: E741
        th, fs = int(3 * big), 0.8 * big
        tw = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, fs, th)[0][0]
        cv2.rectangle(frame, (l, t), (r, b), color, th)
        cv2.rectangle(frame, (l, b), (max(r, l + tw + 14), b + int(34 * big)), color, cv2.FILLED)
        cv2.putText(frame, text, (l + 7, b + int(25 * big)), cv2.FONT_HERSHEY_SIMPLEX, fs, (255, 255, 255), th)


def brighten_if_dark(frame):
    """In dim light, evens out the brightness (CLAHE on the light channel) so faces keep
    their detail; normal pictures are left unchanged. Returns (picture, was_brightened)."""
    level = float(getattr(config, "LOW_LIGHT_LEVEL", 90))
    small = cv2.resize(frame, (160, 90))
    if level <= 0 or cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).mean() >= level:
        return frame, False
    ycc = cv2.cvtColor(frame, cv2.COLOR_BGR2YCrCb)
    clahe = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8))
    ycc[:, :, 0] = clahe.apply(ycc[:, :, 0])
    return cv2.cvtColor(ycc, cv2.COLOR_YCrCb2BGR), True


def find_faces(frame, scale):
    """Finds faces in a smaller copy (fast), then reads each face from the FULL picture:
    a face is only about 60 pixels wide in the small copy, too few for a reliable match,
    but 200+ pixels in the full picture. Returns (boxes in full-picture pixels, encodings)."""
    work, _dim = brighten_if_dark(frame)
    small = cv2.resize(work, (0, 0), fx=scale, fy=scale)
    found = face_recognition.face_locations(np.ascontiguousarray(small[:, :, ::-1]), model="hog")
    fh, fw = work.shape[:2]
    locs = [
        (max(0, int(t / scale)), min(fw - 1, int(r / scale)), min(fh - 1, int(b / scale)), max(0, int(l / scale)))
        for t, r, b, l in found  # noqa: E741
    ]
    encs = face_recognition.face_encodings(np.ascontiguousarray(work[:, :, ::-1]), known_face_locations=locs)
    return locs, encs


def _face_worker(conn, scale):
    """Runs in a separate process, so the heavy face work never pauses the TV picture."""
    while True:
        frame = conn.recv()
        if frame is None:
            break
        conn.send(find_faces(frame, scale))


class FaceFinder:
    """find_faces() in a helper process when possible (smooth TV picture), else in-process."""

    def __init__(self, scale):
        self.scale, self.conn, self.proc = scale, None, None
        try:
            import multiprocessing as mp

            ctx = mp.get_context("fork")
            self.conn, child = ctx.Pipe()
            self.proc = ctx.Process(target=_face_worker, args=(child, scale), daemon=True)
            self.proc.start()
        except Exception as exc:  # noqa: BLE001
            print("Face work runs in the main process (%s)." % exc)
            self.conn = None

    def __call__(self, frame):
        if self.conn is not None and self.proc.is_alive():
            self.conn.send(frame)
            return self.conn.recv()
        return find_faces(frame, self.scale)

    def close(self):
        if self.conn is not None:
            try:
                self.conn.send(None)
            except OSError:
                pass


def find_camera(setting):
    """Returns what to open with OpenCV.

    setting = 0, 1, ...   a camera number (laptop webcam, or a Pi 4 with one USB webcam)
    setting = "usb"       the first USB webcam (needed on a Raspberry Pi 5, where the
                          Camera Module 3 and the Pi's video hardware also appear as cameras)
    setting = "/dev/..."  an exact device path
    """
    if setting != "usb":
        return setting
    import glob
    import os

    for pattern in ("/dev/v4l/by-id/usb-*-video-index0", "/dev/v4l/by-path/*usb*-video-index0"):
        found = sorted(glob.glob(pattern))
        if found:
            return os.path.realpath(found[0])
    sys.exit("No USB webcam found. Plug the webcam into a USB port of the Pi, then run again.")


def main():
    finder = FaceFinder(config.FRAME_SCALE)  # started first, before any other thread
    api = Backend()
    api.login()
    print(
        "Signed in to %s as %s. Camera guards evacuation center %s."
        % (api.base, config.USERNAME, config.EVACUATION_CENTER_ID)
    )

    device = find_camera(config.CAMERA_INDEX)
    cam = cv2.VideoCapture(device, cv2.CAP_V4L2)
    cam.set(cv2.CAP_PROP_BUFFERSIZE, 1)  # always use the newest frame (avoids the multi-second lag)
    # Picture size from the webcam. MJPG lets USB webcams send large pictures at full speed.
    cam_w = int(getattr(config, "CAMERA_WIDTH", 0) or 0)
    cam_h = int(getattr(config, "CAMERA_HEIGHT", 0) or 0)
    if cam_w and cam_h:
        cam.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        cam.set(cv2.CAP_PROP_FRAME_WIDTH, cam_w)
        cam.set(cv2.CAP_PROP_FRAME_HEIGHT, cam_h)
    if getattr(config, "CAMERA_FPS", 0):
        cam.set(cv2.CAP_PROP_FPS, int(config.CAMERA_FPS))
    if not cam.isOpened():
        sys.exit(
            "Cannot open camera %s. Check the USB webcam cable, and close any other program "
            "using it (for example a browser tab)." % device
        )
    ok, first = cam.read()  # report the size the webcam really sends, not the size asked for
    if ok:
        real_h, real_w = first.shape[:2]
    else:
        real_w, real_h = int(cam.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cam.get(cv2.CAP_PROP_FRAME_HEIGHT))
    print("Entrance camera: %s at %dx%d" % (device, real_w, real_h))
    if cam_w and cam_h and (real_w, real_h) != (cam_w, cam_h):
        print(
            "Note: asked for %dx%d but the webcam sends %dx%d. Pick a size it offers: "
            "v4l2-ctl -d %s --list-formats-ext | grep Size" % (cam_w, cam_h, real_w, real_h, device)
        )
    stream = None
    port = getattr(config, "STREAM_PORT", 8081)
    if port:
        try:
            stream = Stream(port)
            print("Live picture for TV Mode: http://<this Pi's address>:%d/stream.mjpg" % port)
        except OSError as exc:
            print("Live picture not shared (port %s busy: %s)" % (port, exc))

    grabber = Grabber(cam, stream)
    last_seq = 0
    last_why = 0.0  # last "why not matched" line in the log (at most one every 2 seconds)

    ids, names, vecs, where = [], [], [], {}
    last_load = 0.0
    last_action = {}  # evacuee id -> time of last check-in/transfer
    streak = {}  # evacuee id -> (checked frames in a row matched to them, number of the last such frame)
    frame_no = 0  # counts the frames the face check has finished
    tolerance = getattr(config, "MATCH_TOLERANCE", 0.42)
    margin = getattr(config, "MATCH_MARGIN", 0.06)
    confirm = max(1, int(getattr(config, "CONFIRM_FRAMES", 3)))
    # A real resident matches several of their own saved photos (average, left, front, right);
    # a stranger who only resembles them usually matches one at most.
    agree = max(1, int(getattr(config, "SIGNATURE_AGREE", 2)))
    scale = config.FRAME_SCALE
    last_beat = 0.0  # last "camera is running" report to the server
    # Speed measurement (thesis Chapter 4): when did THIS person's face first appear?
    # Each face is followed from frame to frame by its position, so a bystander or the previous
    # evacuee still in view does not make the next person's time look longer.
    tracks = []  # [{"x", "y", "size", "first", "last"}], one per face seen recently
    FACE_GAP = 1.0  # a face that is gone for this many seconds is forgotten

    def follow_faces(locs, t):
        """Returns, for each face in this frame, the time that face first appeared."""
        nonlocal tracks
        tracks = [tr for tr in tracks if t - tr["last"] <= FACE_GAP]
        used, firsts = set(), []
        for top, right, bottom, left in locs:
            x, y, size = (left + right) / 2, (top + bottom) / 2, max(right - left, bottom - top)
            best, best_d = None, None
            for k, tr in enumerate(tracks):
                d = ((tr["x"] - x) ** 2 + (tr["y"] - y) ** 2) ** 0.5
                if k not in used and d <= max(size, tr["size"]) and (best_d is None or d < best_d):
                    best, best_d = k, d
            if best is None:
                tracks.append({"x": x, "y": y, "size": size, "first": t, "last": t})
                best = len(tracks) - 1
            else:
                tracks[best].update(x=x, y=y, size=size, last=t)
            used.add(best)
            firsts.append(tracks[best]["first"])
        return firsts

    def report_timing(eid, action, resp, t_rec, t_saved, frame_ms, dist, face_since):
        rec_id = None
        try:
            rec_id = resp.json().get("id")
        except ValueError:
            pass
        try:
            api.call(
                "POST",
                "/recognition/timings",
                json={
                    "evacuee_id": eid,
                    "center_id": config.EVACUATION_CENTER_ID,
                    "action": action,
                    "record_id": rec_id if isinstance(rec_id, int) else None,
                    "face_seen_at": face_since,
                    "recognized_at": t_rec,
                    "saved_at": t_saved,
                    "frame_ms": frame_ms,
                    "distance": dist,
                    "width": real_w,
                    "height": real_h,
                    "frame_scale": scale,
                },
            )
        except requests.RequestException:
            pass  # a missed measurement never stops recognition
        print(
            "  timing: recognized %.2f s after the face appeared, saved %.2f s later (frame %.0f ms)"
            % (t_rec - (face_since or t_rec), t_saved - t_rec, frame_ms)
        )

    try:
        while True:
            now = time.time()
            if now - last_load > config.ENROLLED_FACES_REFRESH_SECONDS:
                r = api.call(
                    "GET", "/evacuees/enrolled_faces?center_id=%s" % config.EVACUATION_CENTER_ID
                )
                if r.status_code == 200:
                    ids, names, vecs = parse_faces(r.json())
                s = api.call("GET", "/dashboard/summary")
                if s.status_code == 200:
                    where = {}
                    for b in s.json().get("barangays", []):
                        for c in b.get("centers", []):
                            for p in c.get("evacuees", []):
                                where[p["id"]] = c["id"]
                print("Loaded %d enrolled face(s)." % len(ids))
                last_load = now

            if now - last_beat > 15:  # lets the website show "Camera on"
                try:
                    api.call(
                        "POST",
                        "/camera/heartbeat",
                        json={
                            "center_id": config.EVACUATION_CENTER_ID,
                            "kind": "entrance",
                            "stream_port": stream.port if stream else None,
                        },
                    )
                except requests.RequestException:
                    pass  # server briefly unreachable; recognition keeps running
                last_beat = now

            seq, frame, t_cap = grabber.latest()
            if frame is None or seq == last_seq:
                time.sleep(0.005)
                continue
            last_seq = seq
            frame_no += 1
            locs, encs = finder(frame)
            t_done = time.time()
            frame_ms = (t_done - t_cap) * 1000
            firsts = follow_faces(locs, t_cap)
            marks = []

            # One person can only stand in one place. If two faces in the same frame both match
            # the same resident (for example a relative who looks alike, or a small face far
            # behind), only the closer match keeps the name; the other face is not matched.
            dists, best_face = [], {}
            if vecs:
                for k_face, enc in enumerate(encs):
                    d = face_recognition.face_distance(vecs, enc)
                    dists.append(d)
                    j = int(np.argmin(d))
                    if d[j] <= tolerance and (ids[j] not in best_face or d[j] < best_face[ids[j]][1]):
                        best_face[ids[j]] = (k_face, float(d[j]))

            for k_face, ((top, right, bottom, left), face_since) in enumerate(zip(locs, firsts)):  # noqa: B905
                label, color = "Not registered", (0, 0, 220)
                shown = label
                if vecs:
                    dist = dists[k_face]
                    order = np.argsort(dist)
                    i = int(order[0])
                    # Clear winner: the best match must also beat the next-closest OTHER person
                    # by a margin, so two similar-looking residents are not confused. (A person can
                    # have several signatures, one per photo; those do not count against them.)
                    others = [dist[k] for k in order[1:] if ids[k] != ids[i]]
                    clear = not others or others[0] - dist[i] >= margin
                    taken = dist[i] <= tolerance and best_face.get(ids[i], (k_face,))[0] != k_face
                    own = [dist[k] for k in range(len(ids)) if ids[k] == ids[i]]
                    votes = sum(1 for d in own if d <= tolerance)
                    weak = dist[i] <= tolerance and votes < min(agree, len(own))
                    if dist[i] <= tolerance and clear and not taken and not weak:
                        eid, name = ids[i], names[i]
                        # Count CHECKED frames, not seconds: with many faces in view one check can
                        # take over a second, and a time limit would keep resetting the count, leaving
                        # everyone on "Checking...". One frame in between may miss (blur, a turn).
                        n, last_no = streak.get(eid, (0, -9))
                        n = n + 1 if frame_no - last_no <= 2 else 1
                        streak[eid] = (n, frame_no)
                    else:
                        eid, n = None, 0
                        if t_cap - last_why >= 2.0:  # explains "Not registered" in the service log
                            last_why = t_cap
                            j = next((k for k in order[1:] if ids[k] != ids[i]), None)
                            if dist[i] > tolerance:
                                why = "closest is %s at %.3f, above MATCH_TOLERANCE %.2f" % (names[i], dist[i], tolerance)
                            elif weak:
                                why = "only %d of %s's %d saved photos match (need %d)" % (
                                    votes, names[i], len(own), min(agree, len(own)))
                            elif taken:
                                why = "looks like %s at %.3f, but another face in view matches %s better (%.3f)" % (
                                    names[i], dist[i], names[i], best_face[ids[i]][1])
                            else:
                                why = "%s at %.3f and %s at %.3f are too close to tell apart (MATCH_MARGIN %.2f)" % (
                                    names[i], dist[i], names[j], dist[j], margin)
                            print("Not matched: " + why)
                    if eid is not None and n < confirm:
                        # Matched in this frame only: wait for the next frame(s) to agree.
                        label, color = "Checking... (%.2f)" % dist[i], (0, 170, 220)
                        shown = "Checking..."
                    elif eid is not None:
                        label, color = "%s (%.2f)" % (name, dist[i]), (0, 170, 0)
                        shown = name
                        if now - last_action.get(eid, 0) > config.CHECKIN_COOLDOWN_SECONDS:
                            last_action[eid] = now
                            here = where.get(eid)
                            if here == config.EVACUATION_CENTER_ID:
                                print(
                                    "%s is already inside this center (match %.3f)."
                                    % (name, dist[i])
                                )
                            elif here is not None:
                                r = api.call(
                                    "POST",
                                    "/transfers",
                                    json={
                                        "evacuee_id": eid,
                                        "from_center_id": here,
                                        "to_center_id": config.EVACUATION_CENTER_ID,
                                    },
                                )
                                if r.status_code in (200, 201):
                                    t_saved = time.time()
                                    print(
                                        "TRANSFERRED %s from center %s (match %.3f)"
                                        % (name, here, dist[i])
                                    )
                                    report_timing(eid, "transfer", r, t_done, t_saved, frame_ms, float(dist[i]), face_since)
                                    where[eid] = config.EVACUATION_CENTER_ID
                                else:
                                    print("Transfer failed for %s: %s" % (name, r.text[:120]))
                            else:
                                r = api.call(
                                    "POST",
                                    "/checkin",
                                    json={
                                        "evacuee_id": eid,
                                        "evacuation_center_id": config.EVACUATION_CENTER_ID,
                                        "event_type": "check_in",
                                    },
                                )
                                if r.status_code in (200, 201):
                                    t_saved = time.time()
                                    print("CHECKED IN %s (match %.3f)" % (name, dist[i]))
                                    report_timing(eid, "check_in", r, t_done, t_saved, frame_ms, float(dist[i]), face_since)
                                    where[eid] = config.EVACUATION_CENTER_ID
                                else:
                                    print("Check-in failed for %s: %s" % (name, r.text[:120]))
                text = label if config.SHOW_PREVIEW else shown  # TV shows the name only
                marks.append(((top, right, bottom, left), text, color))

            grabber.set_marks(marks)

            if config.SHOW_PREVIEW and grabber.view is not None:
                cv2.imshow("AiVacuwise entrance camera (press q to stop)", grabber.view)
                if cv2.waitKey(1) & 0xFF == ord("q"):
                    break
    except KeyboardInterrupt:
        pass
    finally:
        grabber.running = False
        finder.close()
        time.sleep(0.1)
        cam.release()
        if config.SHOW_PREVIEW:
            cv2.destroyAllWindows()
        print("Entrance camera stopped.")


if __name__ == "__main__":
    main()
