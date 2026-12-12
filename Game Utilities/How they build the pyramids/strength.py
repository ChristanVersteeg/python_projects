from collections import deque
import ctypes
import time
import dxcam
import numpy as np
from pynput import keyboard

REL_LEFT = 0.353
REL_WIDTH = 0.294
REL_MID_Y = 0.841
STRIP_HEIGHT = 8

WHITE_MIN_R = 234
WHITE_MIN_G = 226
WHITE_MIN_B = 188

BAR_MIN_R = 205
BAR_MIN_G = 195
BAR_MIN_B = 155

CLICK_LATENCY_SEC = 0.034
MAX_LEAD_PX = 48.0
MAX_REASONABLE_VX = 7500.0

MAX_HIT_PADDING_PX = 5.0
MIN_HIT_PADDING_PX = 1.5
NARROW_TARGET_PX = 38
DEFAULT_CONSECUTIVE_HITS = 2

POST_CLICK_LOCKOUT_SEC = 0.55
WINDOW_REFRESH_INTERVAL = 1.0
TARGET_CAPTURE_FPS = 144

user32 = ctypes.windll.user32
winmm = ctypes.windll.winmm

INPUT_MOUSE = 0
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class INPUT(ctypes.Structure):
    class _INPUT(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT)]

    _anonymous_ = ("_input",)
    _fields_ = [("type", ctypes.c_ulong), ("_input", _INPUT)]


def send_left_click():
    extra = ctypes.c_ulong(0)
    down = INPUT(
        type=INPUT_MOUSE,
        mi=MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTDOWN, 0, ctypes.pointer(extra)),
    )
    up = INPUT(
        type=INPUT_MOUSE,
        mi=MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTUP, 0, ctypes.pointer(extra)),
    )
    arr = (INPUT * 2)(down, up)
    user32.SendInput(2, arr, ctypes.sizeof(INPUT))


auto_click = False
recording = False
running = True
start_perf = 0.0
last_click_time = 0.0
prev_needle_x = None
prev_t = None
prev_scanline = None
samples = deque(maxlen=5)
vx = 0.0
consecutive_hits = 0
armed = True
cached_region = None
active_region_tuple = None
last_win_check = 0.0
events = []


def compute_bar_region():
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    rect = RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None
    w = rect.right - rect.left
    h = rect.bottom - rect.top
    if w <= 0 or h <= 0:
        return None
    mid_y = int(round(rect.top + h * REL_MID_Y))
    left = int(round(rect.left + w * REL_LEFT))
    top = mid_y - (STRIP_HEIGHT // 2)
    width = int(round(w * REL_WIDTH))
    return {
        "left": left,
        "top": top,
        "width": width,
        "height": STRIP_HEIGHT,
        "bbox": (left, top, left + width, top + STRIP_HEIGHT),
    }


def find_runs(mask_1d: np.ndarray, min_len: int = 1):
    if mask_1d.size == 0:
        return []
    padded = np.empty(mask_1d.size + 2, dtype=bool)
    padded[0] = False
    padded[-1] = False
    padded[1:-1] = mask_1d
    starts = np.flatnonzero(padded[1:] & ~padded[:-1])
    ends = np.flatnonzero(~padded[1:] & padded[:-1]) - 1
    return [(int(s), int(e)) for s, e in zip(starts, ends) if (e - s + 1) >= min_len]


def fit_velocity(pts):
    if len(pts) < 2:
        return 0.0
    ts = np.array([p[0] for p in pts], dtype=np.float64)
    xs = np.array([p[1] for p in pts], dtype=np.float64)
    t0 = ts[0]
    dt = ts - t0
    span = dt[-1]
    if span <= 0.004:
        return 0.0
    mean_t = np.mean(dt)
    mean_x = np.mean(xs)
    denom = np.sum((dt - mean_t) ** 2)
    if denom <= 1e-9:
        return 0.0
    slope = float(np.sum((dt - mean_t) * (xs - mean_x)) / denom)
    if abs(slope) > MAX_REASONABLE_VX:
        return 0.0
    return slope


def reset_tracker():
    global prev_needle_x, prev_t, prev_scanline, vx, consecutive_hits
    prev_needle_x = None
    prev_t = None
    prev_scanline = None
    samples.clear()
    vx = 0.0
    consecutive_hits = 0


def evaluate_frame(scanline_bgra: np.ndarray, cap_t: float):
    global prev_needle_x, prev_t, vx, consecutive_hits, armed

    row = scanline_bgra[:, :3][:, ::-1].astype(np.float32)
    r, g, b = row[:, 0], row[:, 1], row[:, 2]

    white_mask = (r >= WHITE_MIN_R) & (g >= WHITE_MIN_G) & (b >= WHITE_MIN_B)
    white_runs = find_runs(white_mask, min_len=1)
    if not white_runs:
        reset_tracker()
        armed = True
        return False, None

    ws, we = max(white_runs, key=lambda item: item[1] - item[0])
    target_width = float(we - ws + 1)
    target_center = (ws + we) / 2.0

    bar_mask = (r >= BAR_MIN_R) & (g >= BAR_MIN_G) & (b >= BAR_MIN_B)
    all_runs = find_runs(bar_mask, min_len=1)
    narrow_runs = [(s, e) for (s, e) in all_runs if (e - s + 1) <= 12]

    if narrow_runs and prev_needle_x is not None:
        candidates = [((s + e) / 2.0) for (s, e) in narrow_runs]
        c_x = min(candidates, key=lambda x: abs(x - prev_needle_x))
        if abs(c_x - prev_needle_x) <= 80:
            needle_x = c_x
        else:
            reset_tracker()
            return False, None
    elif narrow_runs:
        outside = [((s + e) / 2.0) for (s, e) in narrow_runs if e < ws - 2 or s > we + 2]
        needle_x = outside[0] if outside else ((narrow_runs[0][0] + narrow_runs[0][1]) / 2.0)
    else:
        peak_x = float(np.argmax(0.299 * r + 0.587 * g + 0.114 * b))
        if prev_needle_x is not None and abs(peak_x - prev_needle_x) <= 80:
            needle_x = peak_x
        elif prev_needle_x is None:
            needle_x = peak_x
        else:
            reset_tracker()
            return False, None

    if prev_needle_x is not None and prev_t is not None:
        dt = cap_t - prev_t
        dx = needle_x - prev_needle_x
        if 0.002 < dt < 0.08:
            inst_vx = dx / dt
            if abs(inst_vx) <= MAX_REASONABLE_VX and vx != 0.0 and (inst_vx * vx) < 0 and abs(dx) > 5.0:
                samples.clear()
                vx = 0.0
                consecutive_hits = 0

    samples.append((cap_t, needle_x))
    fitted_vx = fit_velocity(samples)
    if fitted_vx != 0.0:
        vx = fitted_vx

    prev_needle_x = needle_x
    prev_t = cap_t

    scaled_padding = min(MAX_HIT_PADDING_PX, max(MIN_HIT_PADDING_PX, target_width * 0.15))
    lo = ws - scaled_padding
    hi = we + scaled_padding

    if not armed:
        if needle_x < (lo - 6.0) or needle_x > (hi + 6.0):
            armed = True
        else:
            return False, None

    lead_px = float(np.clip(vx * CLICK_LATENCY_SEC, -MAX_LEAD_PX, MAX_LEAD_PX))
    lookahead_x = needle_x + lead_px

    dist_to_center = target_center - needle_x
    moving_toward_target = (abs(vx) <= 250.0) or ((dist_to_center * vx) > 0.0)

    eta = None
    eta_hit = False
    if abs(vx) > 250.0 and (dist_to_center * vx) > 0.0:
        eta = dist_to_center / vx
        eta_hit = (0.0 <= eta <= CLICK_LATENCY_SEC)

    in_range_on_approach = False
    if moving_toward_target:
        if vx >= 0.0:
            in_range_on_approach = (needle_x <= hi) and (lookahead_x >= lo)
        else:
            in_range_on_approach = (needle_x >= lo) and (lookahead_x <= hi)

    req_hits = 1 if target_width <= NARROW_TARGET_PX else DEFAULT_CONSECUTIVE_HITS
    fired = False
    if in_range_on_approach or eta_hit:
        consecutive_hits += 1
        if consecutive_hits >= req_hits:
            consecutive_hits = 0
            armed = False
            fired = True
    else:
        consecutive_hits = 0

    info = {
        "x": round(needle_x, 1),
        "vx": round(vx, 0),
        "win": (ws, we),
        "center": round(target_center, 1),
        "lead_x": round(lookahead_x, 1),
        "eta": round(eta, 4) if eta is not None else None,
    }
    return fired, info


def print_recent_clicks(recorded_events, max_clicks=10, lookback=8):
    click_indices = [i for i, e in enumerate(recorded_events) if e[1] == "CLICK"]
    if not click_indices:
        print("No clicks recorded.")
        return
    for idx in click_indices[-max_clicks:]:
        t_click = recorded_events[idx][0]
        start_i = max(0, idx - lookback)
        print(f"\n--- CLICK at {t_click:.4f}s ---")
        for e in recorded_events[start_i : idx + 2]:
            print(" ", e)


def on_press(key):
    global auto_click, recording, running, start_perf, cached_region, last_win_check, armed
    if key == keyboard.Key.f7:
        if not recording:
            events.clear()
            start_perf = time.perf_counter()
            recording = True
            print("[REC ON]")
        else:
            recording = False
            print(f"\n[REC OFF] {len(events)} entries")
            print_recent_clicks(events, max_clicks=10, lookback=8)
    elif key == keyboard.Key.f8:
        auto_click = not auto_click
        reset_tracker()
        armed = True
        if auto_click:
            cached_region = compute_bar_region()
            last_win_check = time.perf_counter()
        print(f"[AUTO {'ON' if auto_click else 'OFF'}]")
    elif key == keyboard.Key.f9:
        running = False
        return False


def sync_capture_region(camera, new_region):
    global active_region_tuple
    if not new_region:
        return
    bbox = new_region["bbox"]
    if bbox != active_region_tuple:
        if camera.is_capturing:
            camera.stop()
        camera.start(region=bbox, target_fps=TARGET_CAPTURE_FPS)
        active_region_tuple = bbox


def main():
    global last_click_time, cached_region, active_region_tuple, last_win_check, armed, prev_scanline

    winmm.timeBeginPeriod(1)
    camera = dxcam.create(output_color="BGRA")
    try:
        print("F7: Start/Stop Rec | F8: Toggle Auto-Click | F9: Quit")
        listener = keyboard.Listener(on_press=on_press)
        listener.start()

        while running:
            if not auto_click and not recording:
                if camera.is_capturing:
                    camera.stop()
                    active_region_tuple = None
                    prev_scanline = None
                time.sleep(0.02)
                continue

            now = time.perf_counter()
            if cached_region is None or (now - last_win_check) >= WINDOW_REFRESH_INTERVAL:
                reg = compute_bar_region()
                if reg is not None:
                    cached_region = reg
                last_win_check = now

            if not cached_region:
                time.sleep(0.01)
                continue

            sync_capture_region(camera, cached_region)

            cap_t = time.perf_counter()
            shot = camera.get_latest_frame()
            if shot is None:
                time.sleep(0.0005)
                continue

            scanline = shot[shot.shape[0] // 2]
            if prev_scanline is not None and scanline.shape == prev_scanline.shape and np.array_equal(scanline, prev_scanline):
                time.sleep(0.0005)
                continue
            prev_scanline = scanline

            fired, info = evaluate_frame(scanline, cap_t)
            if recording and info is not None:
                events.append((round(cap_t - start_perf, 4), "F", info))

            if auto_click and fired and (time.perf_counter() - last_click_time) >= POST_CLICK_LOCKOUT_SEC:
                send_left_click()
                click_t = time.perf_counter()
                last_click_time = click_t
                if recording:
                    events.append((round(click_t - start_perf, 4), "CLICK", None))
                reset_tracker()
                armed = False
                time.sleep(0.05)

            time.sleep(0.0002)
    finally:
        try:
            if camera.is_capturing:
                camera.stop()
        finally:
            camera.release()
            winmm.timeEndPeriod(1)


if __name__ == "__main__":
    main()
