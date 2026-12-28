"""Settings for the AiVacuwise entrance camera client (laptop or Raspberry Pi)."""

# Where the FastAPI backend runs. On the server laptop itself, use 127.0.0.1.
# On the Raspberry Pi, use the laptop's static IP: "http://192.168.100.200:8000"
BACKEND_URL = "http://127.0.0.1:8000"

# Barangay official account the camera signs in with (test account).
USERNAME = "brgytest"
PASSWORD = "TestPass123!"  # noqa: S105

# The evacuation center this camera guards. 1 = Test Elementary School.
EVACUATION_CENTER_ID = 2

# Which camera watches the entrance:
#   0      = the first webcam (laptop built-in camera, or a Pi 4 with one USB webcam)
#   "usb"  = the first USB webcam. Use this on the Raspberry Pi 5, because the Camera
#            Module 3 (used for pre-registration) also shows up as a camera there.
CAMERA_INDEX = 0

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

# Detection runs on a smaller copy of each frame for speed. 0.25 = quarter size (Pi),
# 0.5 = half size (laptop, better for faces farther away).
FRAME_SCALE = 0.5

# True shows a window with boxes and names (needs a screen). False prints to the terminal only.
SHOW_PREVIEW = True

# Port where the live picture (with face boxes and names) is shared for the TV Mode page.
# 0 turns it off.
STREAM_PORT = 8081

# ---- Picture quality ----
# Size of the picture taken from the webcam. The UGREEN 2K webcam supports 1280x720 and
# 1920x1080. Larger = sharper and recognizes faces from farther away, but uses more CPU.
# Set both to 0 to use the webcam's default (640x480).
CAMERA_WIDTH = 0  # laptop: keep the webcam default
CAMERA_HEIGHT = 0
CAMERA_FPS = 0

# Width of the live picture sent to TV Mode, and its JPEG quality (1 to 100).
# Higher = sharper on the TV, but more network traffic.
STREAM_WIDTH = 1280
STREAM_QUALITY = 85
