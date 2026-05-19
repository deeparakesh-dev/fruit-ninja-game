"""
╔══════════════════════════════════════════════════════════════════╗
║           FRUIT NINJA AR — Cyberpunk Edition                     ║
║  Controls : Slice fruits with your index finger                  ║
║             ESC = Quit  |  R = Restart (game over screen)        ║
╚══════════════════════════════════════════════════════════════════╝

Folder structure expected:
  main.py
  fruits/
    apple.png
    orange.png
    watermelon.png

Install:
  pip install opencv-python mediapipe numpy

Run:
  python main.py

Camera fix: If camera fails, change CAM_INDEX = 0 to 1 or 2 below.
"""

import cv2
import mediapipe as mp
import numpy as np
import math
import random
import time
import os
import sys

# ─────────────────────────────────────────────────────────────────
# CONFIGURATION
# ─────────────────────────────────────────────────────────────────
CAM_INDEX      = 0        # Change if webcam not found
TARGET_FPS     = 30
WIN_W, WIN_H   = 960, 540
MAX_MISSES     = 5        # Game over after this many missed fruits
FRUIT_INTERVAL = 1.2      # Seconds between new fruit spawns
MAX_FRUITS     = 8        # Max simultaneous fruits on screen
TRAIL_LEN      = 8       # Sword trail length
SLICE_SPEED    = 2      # Minimum pixel/frame speed to register a slice

# Neon colour palette  (BGR)
C_CYAN      = (255, 240,  20)
C_PINK      = (180,  40, 255)
C_GREEN     = ( 30, 255, 120)
C_YELLOW    = (  0, 230, 255)
C_WHITE     = (255, 255, 255)
C_ORANGE    = ( 20, 160, 255)
C_RED       = ( 40,  40, 255)
C_DARK      = ( 10,  10,  20)


# ─────────────────────────────────────────────────────────────────
# UTILITY HELPERS
# ─────────────────────────────────────────────────────────────────

def lerp(a, b, t):
    return a + (b - a) * t

def clamp(v, lo, hi):
    return max(lo, min(hi, v))

def overlay_rgba(bg, fg, x, y):
    """Blit an RGBA image onto a BGR background at (x, y) top-left."""
    fh, fw = fg.shape[:2]
    bh, bw = bg.shape[:2]
    x1, y1 = max(x, 0), max(y, 0)
    x2, y2 = min(x + fw, bw), min(y + fh, bh)
    if x2 <= x1 or y2 <= y1:
        return
    sx1, sy1 = x1 - x, y1 - y
    sx2, sy2 = sx1 + (x2 - x1), sy1 + (y2 - y1)
    roi   = bg[y1:y2, x1:x2]
    patch = fg[sy1:sy2, sx1:sx2]
    alpha = patch[:, :, 3:4].astype(np.float32) / 255.0
    rgb   = patch[:, :, :3].astype(np.float32)
    roi[:] = (rgb * alpha + roi.astype(np.float32) * (1 - alpha)).astype(np.uint8)

def draw_glow_circle(img, cx, cy, r, color, layers=4):
    for i in range(layers, 0, -1):
        alpha_f = (i / layers) * 0.55
        overlay = img.copy()
        cv2.circle(overlay, (int(cx), int(cy)), int(r * i * 0.6), color, -1)
        cv2.addWeighted(overlay, alpha_f, img, 1 - alpha_f, 0, img)

def draw_glow_line(img, p1, p2, color, thickness=3, layers=1):
    for i in range(layers, 0, -1):
        a = (i / layers) * 0.6
        ov = img.copy()
        cv2.line(ov, p1, p2, color, thickness * i)
        cv2.addWeighted(ov, a, img, 1 - a, 0, img)
    cv2.line(img, p1, p2, C_WHITE, max(1, thickness - 1))

def neon_text(img, text, pos, scale, color, thickness=2):
    """Renders text with a neon glow effect."""
    x, y = pos
    for glow in range(4, 0, -1):
        a = glow / 5
        ov = img.copy()
        cv2.putText(ov, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX,
                    scale, color, thickness + glow * 2)
        cv2.addWeighted(ov, a * 0.4, img, 1 - a * 0.4, 0, img)
    cv2.putText(img, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX,
                scale, C_WHITE, thickness)


# ─────────────────────────────────────────────────────────────────
# PARTICLE SYSTEM
# ─────────────────────────────────────────────────────────────────

class Particle:
    __slots__ = ('x','y','vx','vy','life','max_life','color','size')

    def __init__(self, x, y, color):
        self.x, self.y = float(x), float(y)
        angle = random.uniform(0, 2 * math.pi)
        speed = random.uniform(3, 11)
        self.vx = math.cos(angle) * speed
        self.vy = math.sin(angle) * speed - random.uniform(2, 6)
        self.life = 1.0
        self.max_life = random.uniform(0.4, 0.9)
        self.color = color
        self.size = random.randint(3, 8)

    def update(self, dt):
        self.x  += self.vx
        self.y  += self.vy
        self.vy += 0.4          # gravity
        self.life -= dt / self.max_life

    def draw(self, img):
        if self.life <= 0:
            return
        a     = clamp(self.life, 0, 1)
        alpha = a * 0.9
        sz    = max(1, int(self.size * a))
        ov    = img.copy()
        cv2.circle(ov, (int(self.x), int(self.y)), sz, self.color, -1)
        cv2.addWeighted(ov, alpha, img, 1 - alpha, 0, img)


# ─────────────────────────────────────────────────────────────────
# FRUIT HALF (after slicing)
# ─────────────────────────────────────────────────────────────────

class FruitHalf:
    def __init__(self, img_rgba, cx, cy, vx, vy, flip):
        self.img  = cv2.flip(img_rgba, 1) if flip else img_rgba.copy()
        h, w      = self.img.shape[:2]
        # Crop to half
        if flip:
            self.img = self.img[:, :w//2]
        else:
            self.img = self.img[:, w//2:]
        self.x, self.y = float(cx), float(cy)
        self.vx, self.vy = vx, vy
        self.angle = 0.0
        self.spin  = random.uniform(-8, 8)
        self.alpha = 1.0
        self.alive = True

    def update(self, dt):
        self.x     += self.vx
        self.y     += self.vy
        self.vy    += 0.55
        self.angle += self.spin
        self.alpha -= dt * 1.2
        if self.alpha <= 0 or self.y > WIN_H + 100:
            self.alive = False

    def draw(self, img):
        if not self.alive:
            return
        h, w = self.img.shape[:2]
        # Rotate
        M   = cv2.getRotationMatrix2D((w // 2, h // 2), self.angle, 1.0)
        rot = cv2.warpAffine(self.img, M, (w, h), flags=cv2.INTER_LINEAR,
                              borderMode=cv2.BORDER_CONSTANT,
                              borderValue=(0, 0, 0, 0))
        # Apply overall alpha
        rot_f = rot.copy().astype(np.float32)
        rot_f[:, :, 3] *= clamp(self.alpha, 0, 1)
        overlay_rgba(img, rot_f.astype(np.uint8),
                     int(self.x) - w // 2, int(self.y) - h // 2)


# ─────────────────────────────────────────────────────────────────
# FRUIT
# ─────────────────────────────────────────────────────────────────

class Fruit:
    SIZE = 160  # display diameter

    def __init__(self, img_rgba, name):
        self.name    = name
        self.orig    = cv2.resize(img_rgba, (self.SIZE, self.SIZE),
                                  interpolation=cv2.INTER_AREA)
        self.img     = self.orig
        # Random spawn from bottom, arc upward
        self.x       = float(random.randint(100, WIN_W - 100))
        self.y       = float(WIN_H + 20)
        # Velocity — strong upward, slight horizontal drift
        self.vx      = random.uniform(-3.5, 3.5)
        self.vy      = random.uniform(-28, -24)   # high launch
        self.angle   = 0.0
        self.spin    = random.uniform(-5, 5)
        self.alive   = True
        self.sliced  = False
        self.missed  = False
        self.scale   = 1.0
        self.wobble  = 0.0
        # Colour for particles
        self.color   = {'apple':    C_RED,
                        'orange':   C_ORANGE,
                        'watermelon': C_GREEN}.get(name, C_CYAN)

    def update(self, dt):
        self.x    += self.vx
        self.y    += self.vy
        self.vy   += 0.6    # gravity
        self.angle += self.spin
        # Rotate sprite
        # Mark missed if fell below screen without being sliced
        if not self.sliced and self.y > WIN_H + 50:
            self.alive  = False
            self.missed = True

    def draw(self, img):
        if not self.alive:
            return
        overlay_rgba(img, self.img,
                     int(self.x) - self.SIZE // 2,
                     int(self.y) - self.SIZE // 2)

    def hit_test(self, px, py):
        r = self.SIZE // 2
        return math.hypot(self.x - px, self.y - py) < r


# ─────────────────────────────────────────────────────────────────
# SLASH LINE EFFECT
# ─────────────────────────────────────────────────────────────────

class SlashEffect:
    def __init__(self, p1, p2, color):
        self.p1 = p1
        self.p2 = p2
        self.color = color
        self.life  = 1.0

    def update(self, dt):
        self.life -= dt * 3.5

    def draw(self, img):
        if self.life <= 0:
            return
        a = clamp(self.life, 0, 1)
        t = max(1, int(3 * a))
        draw_glow_line(img, self.p1, self.p2, self.color, t)


# ─────────────────────────────────────────────────────────────────
# SCORE POP  (floating score label)
# ─────────────────────────────────────────────────────────────────

class ScorePop:
    def __init__(self, x, y, text, color):
        self.x, self.y = float(x), float(y)
        self.text  = text
        self.color = color
        self.life  = 1.0

    def update(self, dt):
        self.y    -= 1.8
        self.life -= dt * 2.5

    def draw(self, img):
        if self.life <= 0:
            return
        a   = clamp(self.life, 0, 1)
        scl = 0.7 + 0.5 * (1 - a)
        neon_text(img, self.text,
                  (int(self.x), int(self.y)),
                  scl, self.color)


# ─────────────────────────────────────────────────────────────────
# FRUIT LOADER
# ─────────────────────────────────────────────────────────────────

def create_fallback_fruit(name, size=90):
    """Generate a simple coloured circle if PNG not found."""
    img = np.zeros((size, size, 4), dtype=np.uint8)
    colours = {'apple': (40, 40, 220), 'orange': (20, 150, 255),
                'watermelon': (50, 200, 80)}
    c = colours.get(name, (200, 200, 200))
    cv2.circle(img, (size//2, size//2), size//2 - 4, (*c, 255), -1)
    cv2.circle(img, (size//2, size//2), size//2 - 4, (255,255,255,120), 3)
    # Label
    cv2.putText(img, name[:3].upper(), (size//2 - 18, size//2 + 8),
                cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255,255,255,255), 2)
    return img

def load_fruits():
    entries = {
        'apple':      'fruits/apple.png',
        'orange':     'fruits/orange.png',
        'watermelon': 'fruits/watermelon.png',
    }
    loaded = {}
    for name, path in entries.items():
        if os.path.exists(path):
            img = cv2.imread(path, cv2.IMREAD_UNCHANGED)
            if img is not None:
                if img.shape[2] == 3:
                    img = cv2.cvtColor(img, cv2.COLOR_BGR2BGRA)
                loaded[name] = img
                print(f"  ✓ Loaded {path}")
                continue
        print(f"  ⚠  {path} not found — using generated fallback")
        loaded[name] = create_fallback_fruit(name)
    return loaded


# ─────────────────────────────────────────────────────────────────
# HUD  (heads-up display overlay)
# ─────────────────────────────────────────────────────────────────

def draw_hud(img, score, misses, combo, fps):
    h, w = img.shape[:2]

    # Semi-transparent top bar
    bar = img[0:80, :].astype(np.float32)
    bar = bar * 0.45 + np.array(C_DARK, dtype=np.float32) * 0.55
    img[0:80, :] = bar.astype(np.uint8)

    # Score
    neon_text(img, f"SCORE  {score:05d}", (30, 55), 1.1, C_CYAN)

    # Misses as hearts
    miss_x = w // 2 - 80
    for i in range(MAX_MISSES):
        col = C_RED if i < misses else (50, 50, 80)
        cv2.circle(img, (miss_x + i * 38, 40), 13, col, -1)
        if i < misses:
            draw_glow_circle(img, miss_x + i * 38, 40, 13, C_RED, 2)

    # Combo
    if combo >= 2:
        label = f"×{combo} COMBO!"
        neon_text(img, label, (w - 300, 55), 1.0, C_YELLOW)

    # FPS (bottom right, small)
    cv2.putText(img, f"{fps:.0f} fps", (w - 100, h - 12),
                cv2.FONT_HERSHEY_SIMPLEX, 0.45, (80, 80, 80), 1)


# ─────────────────────────────────────────────────────────────────
# GAME OVER SCREEN
# ─────────────────────────────────────────────────────────────────

def draw_game_over(img, score):
    overlay = img.copy()
    cv2.rectangle(overlay, (0, 0), (WIN_W, WIN_H), (5, 5, 15), -1)
    cv2.addWeighted(overlay, 0.72, img, 0.28, 0, img)

    neon_text(img, "GAME  OVER",  (WIN_W//2 - 220, WIN_H//2 - 80), 2.5, C_RED,    3)
    neon_text(img, f"SCORE  {score:05d}", (WIN_W//2 - 170, WIN_H//2 + 10), 1.6, C_CYAN)
    neon_text(img, "Press  R  to  Restart", (WIN_W//2 - 230, WIN_H//2 + 90), 1.1, C_WHITE)
    neon_text(img, "ESC  to  Quit",          (WIN_W//2 - 120, WIN_H//2 + 140), 0.85, (120,120,120))


# ─────────────────────────────────────────────────────────────────
# MAIN GAME
# ─────────────────────────────────────────────────────────────────

def run_game():
    print("\n🍉  FRUIT NINJA AR — Cyberpunk Edition\n")

    # ── Camera ──
    cap = cv2.VideoCapture(CAM_INDEX)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    if not cap.isOpened():
        print(f"ERROR: Cannot open camera {CAM_INDEX}. "
              "Try changing CAM_INDEX at the top of main.py")
        sys.exit(1)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH,  WIN_W)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, WIN_H)
    cap.set(cv2.CAP_PROP_FPS, TARGET_FPS)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)   # reduce latency

    # ── MediaPipe Hands ──
    mp_hands   = mp.solutions.hands
    hands_det  = mp_hands.Hands(
        static_image_mode=False,
        max_num_hands=1,
        model_complexity=0,
        min_detection_confidence=0.4,
        min_tracking_confidence=0.4
    )

    # ── Load fruits ──
    print("Loading fruit assets…")
    fruit_imgs = load_fruits()
    fruit_names = list(fruit_imgs.keys())

    # ── Window ──
    cv2.namedWindow("Fruit Ninja AR", cv2.WINDOW_NORMAL)
    cv2.resizeWindow("Fruit Ninja AR", WIN_W, WIN_H)

    # ── Game state ──
    def reset_state():
        return dict(
            fruits      = [],
            halves      = [],
            particles   = [],
            slashes     = [],
            score_pops  = [],
            score       = 0,
            misses      = 0,
            combo       = 0,
            last_combo_t= 0.0,
            trail       = [],
            last_tip    = None,
            last_spawn  = time.time(),
            game_over   = False,
            fps_timer   = time.time(),
            fps_count   = 0,
            fps_display = 0.0,
        )

    state = reset_state()
    prev_time = time.time()

    while True:
        # ── Frame timing ──
        now = time.time()
        dt  = min(now - prev_time, 0.05)   # cap dt to avoid spiral
        prev_time = now

        # ── FPS counter ──
        state['fps_count'] += 1
        if now - state['fps_timer'] >= 1.0:
            state['fps_display'] = state['fps_count'] / (now - state['fps_timer'])
            state['fps_count']   = 0
            state['fps_timer']   = now

        # ── Grab frame ──
        ret, frame = cap.read()
        if not ret:
            continue
        frame = cv2.flip(frame, 1)
        frame = cv2.resize(frame, (WIN_W, WIN_H))

        # ── Hand tracking ──
        small = cv2.resize(frame, (480, 270))
        rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)

        result = hands_det.process(rgb)
        tip_x, tip_y = None, None

        if result.multi_hand_landmarks:
            lm   = result.multi_hand_landmarks[0].landmark
            tip  = lm[mp.solutions.hands.HandLandmark.INDEX_FINGER_TIP]
            raw_x = int(tip.x * WIN_W)
            raw_y = int(tip.y * WIN_H)

            if 'smooth_x' not in globals():
                smooth_x, smooth_y = raw_x, raw_y

            smooth_x = int(smooth_x * 0.5 + raw_x * 0.5)
            smooth_y = int(smooth_y * 0.5 + raw_y * 0.5)

            tip_x, tip_y = smooth_x, smooth_y

        # ── Build dark cyberpunk frame ──
        # Darken + tint webcam slightly for atmosphere
        canvas = frame.astype(np.float32)
        canvas = canvas * 0.75 + np.array([15, 8, 5], dtype=np.float32)
        canvas = np.clip(canvas, 0, 255).astype(np.uint8)

        if not state['game_over']:
            # ── Spawn fruits ──
            if (now - state['last_spawn'] > FRUIT_INTERVAL and
                    len(state['fruits']) < MAX_FRUITS):
                name = random.choice(fruit_names)
                state['fruits'].append(Fruit(fruit_imgs[name], name))
                state['last_spawn'] = now

            # ── Update fruits ──
            new_fruits = []
            for f in state['fruits']:
                f.update(dt)
                if f.missed:
                    state['misses'] += 1
                    state['combo']   = 0
                    if state['misses'] >= MAX_MISSES:
                        state['game_over'] = True
                elif f.alive:
                    new_fruits.append(f)
            state['fruits'] = new_fruits

            # ── Sword trail ──
            if tip_x is not None:
                state['trail'].append((tip_x, tip_y))
            if len(state['trail']) > TRAIL_LEN:
                state['trail'] = state['trail'][-TRAIL_LEN:]

            # ── Slice detection ──
            if tip_x is not None and state['last_tip'] is not None:
                ltx, lty = state['last_tip']
                speed = math.hypot(tip_x - ltx, tip_y - lty)
                if speed >= SLICE_SPEED:
                    for f in state['fruits']:
                        if f.alive and not f.sliced and f.hit_test(tip_x, tip_y):
                            f.sliced = True
                            f.alive  = False
                            # Combo timing
                            if now - state['last_combo_t'] < 1.2:
                                state['combo'] += 1
                            else:
                                state['combo'] = 1
                            state['last_combo_t'] = now
                            pts = 10 * state['combo']
                            state['score'] += pts

                            # Two halves flying apart
                            spread = random.uniform(4, 8)
                            for flip in [False, True]:
                                hvx = -spread if flip else spread
                                hvy = random.uniform(-8, -3)
                                state['halves'].append(
                                    FruitHalf(f.orig, f.x, f.y, hvx, hvy, flip))

                            # Particles
                            for _ in range(8):
                                state['particles'].append(
                                    Particle(f.x, f.y, f.color))

                            # Slash line
                            state['slashes'].append(
                                SlashEffect((ltx, lty), (tip_x, tip_y), C_CYAN))

                            # Score pop
                            label = f"+{pts}" if state['combo'] == 1 else f"+{pts} ×{state['combo']}"
                            state['score_pops'].append(
                                ScorePop(f.x, f.y - 20, label, C_YELLOW))

            state['last_tip'] = (tip_x, tip_y) if tip_x else None

            # ── Update halves ──
            state['halves'] = [h for h in state['halves'] if h.alive]
            for h in state['halves']:
                h.update(dt)

            # ── Update particles ──
            state['particles'] = [p for p in state['particles'] if p.life > 0]
            for p in state['particles']:
                p.update(dt)

            # ── Update slashes ──
            state['slashes'] = [s for s in state['slashes'] if s.life > 0]
            for s in state['slashes']:
                s.update(dt)

            # ── Update score pops ──
            state['score_pops'] = [sp for sp in state['score_pops'] if sp.life > 0]
            for sp in state['score_pops']:
                sp.update(dt)

            # ── Draw layer: fruits ──
            for f in state['fruits']:
                f.draw(canvas)

            # ── Draw layer: halves ──
            for h in state['halves']:
                h.draw(canvas)

            # ── Draw layer: particles ──
            for p in state['particles']:
                p.draw(canvas)

            # ── Draw layer: slash lines ──
            for s in state['slashes']:
                s.draw(canvas)

            # ── Draw layer: sword trail ──
            trail = state['trail']
            if len(trail) >= 2:
                for i in range(1, len(trail)):
                    a = i / len(trail)
                    t = max(1, int(a * 9))
                    # Colour cycles cyan → pink
                    r = int(lerp(C_PINK[2], C_CYAN[2], a))
                    g = int(lerp(C_PINK[1], C_CYAN[1], a))
                    b = int(lerp(C_PINK[0], C_CYAN[0], a))
                    draw_glow_line(canvas, trail[i-1], trail[i], (b,g,r), t, layers=2)

            # Bright fingertip dot
            if tip_x is not None:
                draw_glow_circle(canvas, tip_x, tip_y, 10, C_CYAN, 4)
                cv2.circle(canvas, (tip_x, tip_y), 5, C_WHITE, -1)

            # ── Draw layer: score pops ──
            for sp in state['score_pops']:
                sp.draw(canvas)

            # ── HUD ──
            draw_hud(canvas, state['score'], state['misses'],
                     state['combo'], state['fps_display'])

        else:
            draw_game_over(canvas, state['score'])

        # ── Show ──
        cv2.imshow("Fruit Ninja AR", canvas)

        # ── Key handling ──
        key = cv2.waitKey(1) & 0xFF
        if key == 27:   # ESC
            break
        if key == ord('r') or key == ord('R'):
            if state['game_over']:
                state = reset_state()

    cap.release()
    cv2.destroyAllWindows()
    hands_det.close()
    print("Thanks for playing! 🍉")


if __name__ == "__main__":
    run_game()