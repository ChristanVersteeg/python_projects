import math
import tkinter as tk
from tkinter import messagebox
import numpy as np
from scipy.interpolate import splprep, splev

TARGET_W = 354
TARGET_H = 170


def smooth_stroke(
    pts: list[tuple[float, float]], smooth_s: float = 45.0, out_count: int = 280
) -> list[tuple[float, float]]:
    """Smooth a single stroke using parametric spline interpolation at higher density."""
    if len(pts) < 4:
        return pts

    deduped = [pts[0]]
    for x, y in pts[1:]:
        if math.hypot(x - deduped[-1][0], y - deduped[-1][1]) > 0.75:
            deduped.append((x, y))

    if len(deduped) < 4:
        return deduped

    xs = np.array([p[0] for p in deduped], dtype=float)
    ys = np.array([p[1] for p in deduped], dtype=float)

    try:
        tck, _ = splprep([xs, ys], s=smooth_s, k=min(3, len(deduped) - 1))
        u_fine = np.linspace(0.0, 1.0, out_count)
        sx, sy = splev(u_fine, tck)
        return list(zip(sx.tolist(), sy.tolist()))
    except Exception:
        return deduped


def points_to_smooth_svg_d(stroke: list[tuple[float, float]]) -> str:
    """Convert dense stroke points into smooth quadratic Bezier (Q) commands."""
    if not stroke:
        return ""
    if len(stroke) == 1:
        x, y = stroke[0]
        return f"M {x:.2f} {y:.2f}"
    if len(stroke) == 2:
        (x0, y0), (x1, y1) = stroke
        return f"M {x0:.2f} {y0:.2f} L {x1:.2f} {y1:.2f}"

    parts = [f"M {stroke[0][0]:.2f} {stroke[0][1]:.2f}"]

    for i in range(1, len(stroke) - 1):
        cx, cy = stroke[i]
        nx, ny = stroke[i + 1]
        mx = (cx + nx) * 0.5
        my = (cy + ny) * 0.5
        parts.append(f"Q {cx:.2f} {cy:.2f} {mx:.2f} {my:.2f}")

    end_x, end_y = stroke[-1]
    parts.append(f"L {end_x:.2f} {end_y:.2f}")
    return " ".join(parts)


class SignatureToJsApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Signature -> Canvas JS Snippet")
        self.root.geometry("760x440")
        self.root.configure(bg="#f3f5f8")

        self.strokes: list[list[tuple[float, float]]] = []
        self.current_stroke: list[tuple[float, float]] = []
        self.smooth_strength = tk.DoubleVar(value=50.0)
        self.ink_color = "#162944"
        self.line_width = 3

        self._build_ui()
        self._bind_events()

    def _build_ui(self) -> None:
        top = tk.Frame(self.root, bg="#f3f5f8", padx=12, pady=10)
        top.pack(fill=tk.X)

        tk.Label(
            top,
            text="Draw in the box (scales to 354x170 #sig)",
            font=("Segoe UI", 11, "bold"),
            bg="#f3f5f8",
            fg="#1f2937",
        ).pack(side=tk.LEFT)

        tk.Label(
            top,
            text="Smoothness:",
            font=("Segoe UI", 10),
            bg="#f3f5f8",
            fg="#374151",
        ).pack(side=tk.LEFT, padx=(16, 4))

        tk.Scale(
            top,
            from_=0.0,
            to=250.0,
            resolution=5.0,
            orient=tk.HORIZONTAL,
            length=110,
            variable=self.smooth_strength,
            bg="#f3f5f8",
            highlightthickness=0,
            command=lambda _v: self._redraw(),
        ).pack(side=tk.LEFT)

        tk.Button(
            top,
            text="Copy JS to Clipboard",
            font=("Segoe UI", 10, "bold"),
            bg="#1d4ed8",
            fg="#ffffff",
            command=self.copy_js_to_clipboard,
        ).pack(side=tk.RIGHT, padx=4)

        tk.Button(
            top,
            text="Undo",
            font=("Segoe UI", 10),
            command=self.undo_stroke,
        ).pack(side=tk.RIGHT, padx=4)

        tk.Button(
            top,
            text="Wissen (Clear)",
            font=("Segoe UI", 10),
            command=self.clear_all,
        ).pack(side=tk.RIGHT, padx=4)

        self.canvas = tk.Canvas(
            self.root,
            bg="#ffffff",
            highlightthickness=1,
            highlightbackground="#cbd5e1",
            cursor="crosshair",
        )
        self.canvas.pack(fill=tk.BOTH, expand=True, padx=16, pady=(0, 8))
        self.canvas.bind("<Configure>", lambda _e: self._redraw())

        self.status_var = tk.StringVar(value="Draw your signature, then click 'Copy JS to Clipboard'.")
        tk.Label(
            self.root,
            textvariable=self.status_var,
            font=("Segoe UI", 9),
            bg="#f3f5f8",
            fg="#4b5563",
            anchor="w",
        ).pack(fill=tk.X, padx=16, pady=(0, 10))

    def _bind_events(self) -> None:
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_motion)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)

    def _on_press(self, event: tk.Event) -> None:
        self.current_stroke = [(float(event.x), float(event.y))]

    def _on_motion(self, event: tk.Event) -> None:
        if not self.current_stroke:
            return
        pt = (float(event.x), float(event.y))
        if math.hypot(pt[0] - self.current_stroke[-1][0], pt[1] - self.current_stroke[-1][1]) >= 1.0:
            self.current_stroke.append(pt)
            self._redraw()

    def _on_release(self, event: tk.Event) -> None:
        if self.current_stroke:
            self.current_stroke.append((float(event.x), float(event.y)))
            if len(self.current_stroke) >= 2:
                self.strokes.append(self.current_stroke)
            self.current_stroke = []
            self._redraw()

    def undo_stroke(self) -> None:
        if self.strokes:
            self.strokes.pop()
            self._redraw()

    def clear_all(self) -> None:
        self.strokes.clear()
        self.current_stroke.clear()
        self._redraw()

    def _get_smoothed_strokes(self) -> list[list[tuple[float, float]]]:
        s_val = float(self.smooth_strength.get())
        all_strokes = self.strokes + ([self.current_stroke] if len(self.current_stroke) >= 2 else [])
        result: list[list[tuple[float, float]]] = []
        for st in all_strokes:
            smoothed = smooth_stroke(st, smooth_s=s_val, out_count=280)
            if len(smoothed) >= 2:
                result.append(smoothed)
        return result

    def _map_to_target_box(self, smoothed_strokes: list[list[tuple[float, float]]]) -> list[list[tuple[float, float]]]:
        all_pts = [p for st in smoothed_strokes for p in st]
        if not all_pts:
            return []

        min_x = min(p[0] for p in all_pts)
        max_x = max(p[0] for p in all_pts)
        min_y = min(p[1] for p in all_pts)
        max_y = max(p[1] for p in all_pts)

        src_w = max(max_x - min_x, 1.0)
        src_h = max(max_y - min_y, 1.0)

        pad_x = 20.0
        pad_y = 16.0
        avail_w = TARGET_W - 2 * pad_x
        avail_h = TARGET_H - 2 * pad_y
        scale = min(avail_w / src_w, avail_h / src_h)

        offset_x = (TARGET_W - src_w * scale) / 2.0 - min_x * scale
        offset_y = (TARGET_H - src_h * scale) / 2.0 - min_y * scale

        mapped: list[list[tuple[float, float]]] = []
        for st in smoothed_strokes:
            mapped.append([(x * scale + offset_x, y * scale + offset_y) for x, y in st])
        return mapped

    def build_svg_path_d(self) -> str:
        smoothed = self._get_smoothed_strokes()
        mapped = self._map_to_target_box(smoothed)
        parts = [points_to_smooth_svg_d(st) for st in mapped if st]
        return " ".join(p for p in parts if p)

    def build_js_snippet(self) -> str:
        d = self.build_svg_path_d()
        return (
            "(() => {\n"
            '  const canvas = document.getElementById("sig");\n'
            "  if (!canvas) return console.warn('Canvas #sig not found');\n"
            '  const ctx = canvas.getContext("2d");\n'
            "  ctx.clearRect(0, 0, canvas.width, canvas.height);\n"
            '  ctx.lineCap = "round";\n'
            '  ctx.lineJoin = "round";\n'
            f"  ctx.lineWidth = {self.line_width};\n"
            f'  ctx.strokeStyle = "{self.ink_color}";\n'
            f'  ctx.stroke(new Path2D("{d}"));\n'
            "})();"
        )

    def copy_js_to_clipboard(self) -> None:
        d = self.build_svg_path_d()
        if not d:
            messagebox.showwarning("Nothing drawn", "Draw your signature first before copying.")
            return

        js_code = self.build_js_snippet()
        self.root.clipboard_clear()
        self.root.clipboard_append(js_code)
        self.root.update()
        self.status_var.set("Copied smooth JS snippet to clipboard! Paste it into your browser Console.")

    def _redraw(self) -> None:
        self.canvas.delete("all")
        w = self.canvas.winfo_width()
        h = self.canvas.winfo_height()
        if w > 40 and h > 40:
            self.canvas.create_rectangle(
                18, 18, w - 18, h - 18, dash=(5, 4), outline="#cbd5e1"
            )

        for st in self._get_smoothed_strokes():
            if len(st) >= 2:
                flat = [coord for pt in st for coord in pt]
                self.canvas.create_line(
                    *flat,
                    fill=self.ink_color,
                    width=self.line_width,
                    capstyle=tk.ROUND,
                    joinstyle=tk.ROUND,
                    smooth=True,
                )


if __name__ == "__main__":
    root = tk.Tk()
    app = SignatureToJsApp(root)
    root.mainloop()
