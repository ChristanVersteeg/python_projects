from collections import deque
import math
import os
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Any, cast
from PIL import Image, ImageTk

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    HAS_DND = True
except ImportError:
    HAS_DND = False
    DND_FILES = "DND_FILES"  # type: ignore[assignment]
    TkinterDnD = None  # type: ignore[assignment]

ROOT_DIR = Path(__file__).resolve().parent


class BackgroundColorRemover:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Click-to-Remove Color (PNG Exporter)")
        self.root.geometry("980x700")

        self.original_rgba: Image.Image | None = None
        self.current_rgba: Image.Image | None = None
        self.source_stem: str = "output"
        self.history: list[Image.Image] = []
        self.tk_image: ImageTk.PhotoImage | None = None

        # Display scaling info for accurate click-to-pixel mapping
        self.scale = 1.0
        self.offset_x = 0
        self.offset_y = 0

        self._build_ui()
        self._setup_dnd()

    def _build_ui(self):
        toolbar = ttk.Frame(self.root, padding=8)
        toolbar.pack(side=tk.TOP, fill=tk.X)

        ttk.Button(toolbar, text="Open Image", command=self.open_image).pack(side=tk.LEFT, padx=(0, 6))
        self.undo_btn = ttk.Button(toolbar, text="Undo", command=self.undo, state=tk.DISABLED)
        self.undo_btn.pack(side=tk.LEFT, padx=(0, 6))

        ttk.Label(toolbar, text="Tolerance:").pack(side=tk.LEFT, padx=(10, 4))
        self.tolerance_var = tk.IntVar(value=15)
        tolerance_scale = ttk.Scale(
            toolbar,
            from_=0,
            to=120,
            orient=tk.HORIZONTAL,
            variable=self.tolerance_var,
            length=115,
        )
        tolerance_scale.pack(side=tk.LEFT)
        self.tol_label = ttk.Label(toolbar, text="15", width=4)
        self.tol_label.pack(side=tk.LEFT, padx=(4, 10))
        self.tolerance_var.trace_add("write", lambda *_: self.tol_label.config(text=str(self.tolerance_var.get())))

        ttk.Label(toolbar, text="Smooth:").pack(side=tk.LEFT, padx=(6, 4))
        self.smooth_var = tk.IntVar(value=12)
        smooth_scale = ttk.Scale(
            toolbar,
            from_=0,
            to=60,
            orient=tk.HORIZONTAL,
            variable=self.smooth_var,
            length=115,
        )
        smooth_scale.pack(side=tk.LEFT)
        self.smooth_label = ttk.Label(toolbar, text="12", width=4)
        self.smooth_label.pack(side=tk.LEFT, padx=(4, 10))
        self.smooth_var.trace_add("write", lambda *_: self.smooth_label.config(text=str(self.smooth_var.get())))

        self.export_as_btn = ttk.Button(toolbar, text="Export As...", command=self.export_png_as, state=tk.DISABLED)
        self.export_as_btn.pack(side=tk.RIGHT, padx=(6, 0))

        self.export_btn = ttk.Button(toolbar, text="Export PNG", command=self.export_png, state=tk.DISABLED)
        self.export_btn.pack(side=tk.RIGHT)

        # Dark canvas for viewing transparency
        self.canvas = tk.Canvas(self.root, bg="#252526", highlightthickness=0)
        self.canvas.pack(fill=tk.BOTH, expand=True)
        self.canvas.bind("<Button-1>", self.on_canvas_click)
        self.canvas.bind("<Configure>", lambda _e: self.render_image())

        self.status_var = tk.StringVar(
            value="Drag & drop an image here (or click 'Open Image'), then click a region to remove its color."
        )
        status_bar = ttk.Label(self.root, textvariable=self.status_var, padding=(8, 4), relief=tk.SUNKEN)
        status_bar.pack(side=tk.BOTTOM, fill=tk.X)

    def _setup_dnd(self):
        if HAS_DND and TkinterDnD is not None:
            dnd_canvas = cast(Any, self.canvas)
            dnd_canvas.drop_target_register(DND_FILES)
            dnd_canvas.dnd_bind("<<Drop>>", self.on_drop)

    def _parse_dropped_path(self, raw_data: str) -> str:
        path = raw_data.strip()
        if path.startswith("{") and path.endswith("}"):
            path = path[1:-1]
        return path

    def on_drop(self, event):
        path = self._parse_dropped_path(event.data)
        self.load_image(path)

    def open_image(self):
        path = filedialog.askopenfilename(
            title="Select an image",
            filetypes=[
                ("Image files", "*.png *.jpg *.jpeg *.webp *.bmp *.gif"),
                ("All files", "*.*"),
            ],
        )
        if path:
            self.load_image(path)

    def load_image(self, path: str):
        if not os.path.exists(path):
            messagebox.showerror("Error", f"File not found:\n{path}")
            return
        try:
            img = Image.open(path).convert("RGBA")
        except Exception as exc:
            messagebox.showerror("Error", f"Could not open image:\n{exc}")
            return

        self.original_rgba = img
        self.current_rgba = img.copy()
        self.source_stem = Path(path).stem or "output"
        self.history.clear()
        self.undo_btn.config(state=tk.DISABLED)
        self.export_btn.config(state=tk.NORMAL)
        self.export_as_btn.config(state=tk.NORMAL)
        self.status_var.set(
            f"Loaded {os.path.basename(path)} ({img.width}x{img.height}). Click a color area to remove."
        )
        self.render_image()

    def _default_export_dir(self) -> Path:
        return ROOT_DIR / "output 2"

    def render_image(self):
        self.canvas.delete("all")
        img = self.current_rgba
        if img is None:
            w = max(self.canvas.winfo_width(), 200)
            h = max(self.canvas.winfo_height(), 200)
            msg = "Drag & drop an image here" if HAS_DND else "Click 'Open Image' to load a picture"
            self.canvas.create_text(w // 2, h // 2, text=msg, fill="#b0b0b0", font=("Segoe UI", 14))
            return

        cw = max(self.canvas.winfo_width(), 1)
        ch = max(self.canvas.winfo_height(), 1)
        iw, ih = img.size

        self.scale = min(cw / iw, ch / ih, 1.0)
        disp_w = max(1, int(iw * self.scale))
        disp_h = max(1, int(ih * self.scale))
        self.offset_x = (cw - disp_w) // 2
        self.offset_y = (ch - disp_h) // 2

        # Checkerboard behind transparent areas
        tile = 16
        for y in range(self.offset_y, self.offset_y + disp_h, tile):
            for x in range(self.offset_x, self.offset_x + disp_w, tile):
                if ((x // tile) + (y // tile)) % 2 == 0:
                    self.canvas.create_rectangle(
                        x,
                        y,
                        min(x + tile, self.offset_x + disp_w),
                        min(y + tile, self.offset_y + disp_h),
                        fill="#343436",
                        outline="",
                    )

        resample_mode = Image.Resampling.BILINEAR if self.scale < 1.0 else Image.Resampling.NEAREST
        resized = img.resize((disp_w, disp_h), resample_mode)
        self.tk_image = ImageTk.PhotoImage(resized)
        self.canvas.create_image(self.offset_x, self.offset_y, anchor=tk.NW, image=self.tk_image)

    def on_canvas_click(self, event):
        img = self.current_rgba
        if img is None:
            return

        iw, ih = img.size
        disp_w = int(iw * self.scale)
        disp_h = int(ih * self.scale)

        if not (self.offset_x <= event.x < self.offset_x + disp_w and self.offset_y <= event.y < self.offset_y + disp_h):
            return

        px = int((event.x - self.offset_x) / self.scale)
        py = int((event.y - self.offset_y) / self.scale)
        px = max(0, min(iw - 1, px))
        py = max(0, min(ih - 1, py))

        self.history.append(img.copy())
        self.undo_btn.config(state=tk.NORMAL)

        removed_count = self._flood_remove(
            px,
            py,
            self.tolerance_var.get(),
            self.smooth_var.get(),
        )
        self.render_image()
        self.status_var.set(
            f"Removed {removed_count:,} connected pixels around ({px}, {py}) "
            f"[tol={self.tolerance_var.get()}, smooth={self.smooth_var.get()}]."
        )

    def _flood_remove(self, start_x: int, start_y: int, tolerance: int, smooth: int) -> int:
        img = self.current_rgba
        if img is None:
            return 0

        width, height = img.size
        pixels = img.load()
        if pixels is None:
            return 0

        sr, sg, sb, sa = pixels[start_x, start_y]
        if sa == 0:
            return 0

        inner_tol = float(tolerance)
        feather_band = float(smooth) * 2.0
        max_dist = inner_tol + feather_band
        max_dist_sq = max_dist * max_dist

        state = bytearray(width * height)
        queue = deque([(start_x, start_y)])
        state[start_y * width + start_x] = 1
        removed = 0

        def push_neighbors(cx: int, cy: int):
            if cx > 0:
                idx = cy * width + (cx - 1)
                if state[idx] == 0:
                    state[idx] = 1
                    queue.append((cx - 1, cy))
            if cx + 1 < width:
                idx = cy * width + (cx + 1)
                if state[idx] == 0:
                    state[idx] = 1
                    queue.append((cx + 1, cy))
            if cy > 0:
                idx = (cy - 1) * width + cx
                if state[idx] == 0:
                    state[idx] = 1
                    queue.append((cx, cy - 1))
            if cy + 1 < height:
                idx = (cy + 1) * width + cx
                if state[idx] == 0:
                    state[idx] = 1
                    queue.append((cx, cy + 1))

        while queue:
            x, y = queue.popleft()
            r, g, b, a = pixels[x, y]
            if a == 0:
                push_neighbors(x, y)
                continue

            dr = float(r - sr)
            dg = float(g - sg)
            db = float(b - sb)
            dist_sq = dr * dr + dg * dg + db * db

            if dist_sq <= inner_tol * inner_tol:
                pixels[x, y] = (r, g, b, 0)
                removed += 1
                push_neighbors(x, y)
            elif feather_band > 0.0 and dist_sq <= max_dist_sq:
                dist = math.sqrt(dist_sq)
                t = (dist - inner_tol) / feather_band
                t = max(0.0, min(1.0, t))
                factor = t * t * (3.0 - 2.0 * t)
                new_a = max(0, min(a, int(round(a * factor))))
                pixels[x, y] = (r, g, b, new_a)

        return removed

    def undo(self):
        if not self.history:
            return
        self.current_rgba = self.history.pop()
        if not self.history:
            self.undo_btn.config(state=tk.DISABLED)
        self.render_image()
        self.status_var.set("Undid last removal.")

    def _write_png(self, img: Image.Image, out_path: Path) -> bool:
        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            img.save(str(out_path), format="PNG")
            self.status_var.set(f"Exported PNG to {out_path}")
            return True
        except Exception as exc:
            self.status_var.set(f"Export failed: {exc}")
            messagebox.showerror("Export Error", f"Could not save PNG to:\n{out_path}\n\n{exc}")
            return False

    def export_png(self):
        if self.current_rgba is None:
            return
        out_path = self._default_export_dir() / f"{self.source_stem}.png"
        if self._write_png(self.current_rgba, out_path):
            return

        # Only show save dialog if direct export failed
        fallback_path = filedialog.asksaveasfilename(
            title="Choose where to save PNG",
            initialdir=str(ROOT_DIR),
            initialfile=f"{self.source_stem}.png",
            defaultextension=".png",
            filetypes=[("PNG Image", "*.png")],
        )
        if fallback_path:
            self._write_png(self.current_rgba, Path(fallback_path))

    def export_png_as(self):
        if self.current_rgba is None:
            return
        target_dir = self._default_export_dir()
        target_dir.mkdir(parents=True, exist_ok=True)
        path = filedialog.asksaveasfilename(
            title="Export PNG As...",
            initialdir=str(target_dir),
            initialfile=f"{self.source_stem}.png",
            defaultextension=".png",
            filetypes=[("PNG Image", "*.png")],
        )
        if path:
            self._write_png(self.current_rgba, Path(path))


def main():
    root = TkinterDnD.Tk() if (HAS_DND and TkinterDnD is not None) else tk.Tk()
    BackgroundColorRemover(root)
    root.mainloop()


if __name__ == "__main__":
    main()