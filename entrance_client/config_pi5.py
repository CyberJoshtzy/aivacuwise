"""Entrance camera settings for the Raspberry Pi 5 (USB webcam at the evacuation center entrance).

setup_pi5.sh copies this file over config.py on the Pi. Edit the copy on the Pi if needed."""

# Where the FastAPI backend runs. On the server laptop itself, use 127.0.0.1.
# On the Raspberry Pi, use the laptop's static IP: "http://192.168.100.200:8000"
BACKEND_URL = "http://192.168.100.200:8000"

# Barangay official account the camera signs in with (test account).
USERNAME = "brgytest"
PASSWORD = "TestPass123!"  # noqa: S105

# The evacuation center this camera guards. 1 = Test Elementary School.
EVACUATION_CENTER_ID = 1

# Which camera watches the entrance:
#   0      = the first webcam (laptop built-in camera, or a Pi 4 with one USB webcam)
#   "usb"  = the first USB webcam. Use this on the Raspberry Pi 5, because the Camera
#            Module 3 (used for pre-registration) also shows up as a camera there.
CAMERA_INDEX = "usb"

# Face match strictness: lower is stricter. 0.6 (the library default) let a different
# person match an enrolled face. 0.42 rejected a look-alike stranger (matched at 0.46 with 0.5).
MATCH_TOLERANCE = 0.42

# The best match must be this much closer than the next-closest registered person,
# so two similar-looking people are not mixed up.
MATCH_MARGIN = 0.06

# How many frames in a row must agree on the same person before they are checked in.
# One frame alone can be fooled by blur or a side angle; 3 adds only a fraction of a second.
CONFIRM_FRAMES = 3

# A face must match at least this many of the person's saved photos (average, left,
# front, right) before the name is shown. Stops look-alike strangers.
SIGNATURE_AGREE = 2

# Dim light: when the picture's average brightness (0 to 255) is below this, it is evened out
# (CLAHE) before faces are matched. 0 turns this off.
LOW_LIGHT_LEVEL = 90

# Do not check the same person in again within this many seconds.
CHECKIN_COOLDOWN_SECONDS = 300

# Reload enrolled faces (and who is already inside) this often, in seconds.
ENROLLED_FACES_REFRESH_SECONDS = 60

# Detection runs on a smaller copy of each frame for speed. 0.25 = quarter size (Pi).
# With a 1920x1080 picture, 0.25 means faces are searched in a 480x270 copy.
# 0.35 (tested on the Pi 5, Dec 2026) finds faces about 2 to 3 meters away and still
# keeps up; 0.25 is faster but misses people farther from the camera.
FRAME_SCALE = 0.35

# True shows a window with boxes and names (needs a screen). False prints to the terminal only.
SHOW_PREVIEW = True

# Port where the live picture (with face boxes and names) is shared for the TV Mode page.
# 0 turns it off.
STREAM_PORT = 8081

# ---- Picture quality ----
# Size of the picture taken from the webcam. Use a size the webcam really offers
# (check on the Pi with: v4l2-ctl -d /dev/video0 --list-formats-ext | grep Size).
# The UGREEN 2K webcam offers 640x480, 1600x896, 1920x1080, 2560x1440 and 2592x1520,
# but NOT 1280x720 (it silently stays at 640x480 if asked for that).
# Larger = sharper and recognizes faces from farther away, but uses more CPU.
# Set both to 0 to use the webcam's default (640x480).
CAMERA_WIDTH = 1920
CAMERA_HEIGHT = 1080
CAMERA_FPS = 30

# Width of the live picture sent to TV Mode, and its JPEG quality (1 to 100).
# Higher = sharper on the TV, but more network traffic and a busier Pi.
# 960 at 75 keeps TV Mode smooth (about 15 pictures per second) while names stay readable.
STREAM_WIDTH = 960
STREAM_QUALITY = 75
