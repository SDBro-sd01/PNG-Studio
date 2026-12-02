#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PNG Studio  -  crop, resize, rename and batch-process PNG images
================================================================

Install:   pip install customtkinter pillow
Run:       python main.py            (or: python main.py a.png b.png ...)

Features
  * Import one or many PNG files (transparency is kept and shown on a checkerboard)
  * Interactive crop: drag / move / resize handles, ratio presets, exact X / Y / W / H
  * Save (overwrite)  /  Save a copy  /  Save or export all checked images
  * Resize one image or many at once  (pixels or percent, lock / unlock aspect ratio)
  * Rename one file or batch-rename the checked files (name_01.png, name_02.png ...)
  * Live preview (zoom, pan, fit) and a details panel
  * Undo / Redo / Revert, dark and light theme

Shortcuts
  Ctrl+O import   Ctrl+S save   Ctrl+Shift+S save a copy   Ctrl+Z undo   Ctrl+Y redo
  Enter apply crop   Esc clear selection   Ctrl+0 fit to window   Del remove from list
  Mouse wheel zoom   right / middle drag (or left drag outside the Crop tab) pan
"""

from __future__ import annotations

import itertools
import math
import queue
import threading
from concurrent.futures import ThreadPoolExecutor
import os
import re
import sys
import tkinter as tk
import tkinter.font as tkfont
from datetime import datetime
from tkinter import filedialog, messagebox
from typing import Dict, List, Optional, Tuple

try:
    import customtkinter as ctk
    from PIL import Image, ImageTk
except ImportError:  # pragma: no cover
    print("Missing packages. Install them with:\n\n    pip install customtkinter pillow\n")
    sys.exit(1)

try:  # Pillow >= 9.1
    RS = Image.Resampling
except AttributeError:  # pragma: no cover
    RS = Image  # type: ignore

# --------------------------------------------------------------------------- #
#  Constants & theme
# --------------------------------------------------------------------------- #
APP_NAME = "PNG Studio"
MAX_HISTORY = 15          # Preserved: existing undo-history behavior is unchanged.
MAX_DIM = 20000           # safety limit for resize (pixels per side)
MIN_ZOOM, MAX_ZOOM = 0.02, 40.0
HANDLE_HIT = 9            # px radius for grabbing a crop handle

# Colour pairs are (light mode, dark mode)
C_BG = ("#E9ECF0", "#0F1216")
C_PANEL = ("#FFFFFF", "#171B21")
C_CARD = ("#F3F5F8", "#1E232B")
C_HOVER = ("#E6EAF0", "#272D37")
C_BORDER = ("#D5DAE2", "#2C333E")
C_TEXT = ("#171B21", "#E6E9EE")
C_MUTED = ("#667085", "#8B94A3")
C_ACCENT = ("#0B8CA6", "#2BB6CF")
C_ACCENT_H = ("#0A7489", "#52CCE2")
C_ON_ACCENT = ("#FFFFFF", "#06222A")
C_SELECT = ("#D9EEF3", "#1B2F37")
C_SEG = ("#9ADCEA", "#0D6E83")          # selected tab / segment (readable text on it)
C_SEG_H = ("#82D2E3", "#11869E")
C_OK = ("#15803D", "#4ADE80")
C_WARN = ("#B45309", "#FBBF24")
C_ERR = ("#B91C1C", "#F87171")
C_DANGER = ("#DC2626", "#EF4444")
C_DANGER_H = ("#B91C1C", "#F87171")

CROP_LINE = "#35C7E0"     # crop frame colour on the canvas (works on both themes)

RATIOS = {
    "Free": None,
    "Original": "orig",
    "1 : 1": (1, 1),
    "4 : 3": (4, 3),
    "3 : 4": (3, 4),
    "3 : 2": (3, 2),
    "2 : 3": (2, 3),
    "16 : 9": (16, 9),
    "9 : 16": (9, 16),
}

FILTERS = {
    "Lanczos (sharpest)": RS.LANCZOS,
    "Bicubic": RS.BICUBIC,
    "Bilinear": RS.BILINEAR,
    "Nearest (pixel art)": RS.NEAREST,
}

DETAIL_ROWS = [
    ("Name", "name"),
    ("Folder", "folder"),
    ("Dimensions", "dims"),
    ("Aspect ratio", "ratio"),
    ("Format", "fmt"),
    ("DPI", "dpi"),
    ("File size", "size"),
    ("Modified", "mtime"),
    ("Selection", "sel"),
    ("Status", "status"),
]

HANDLE_NAMES = ("nw", "ne", "se", "sw", "n", "s", "e", "w")


# --------------------------------------------------------------------------- #
#  Small helpers
# --------------------------------------------------------------------------- #
def mode_is_dark() -> bool:
    return ctk.get_appearance_mode() == "Dark"


def clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def human_size(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} B"


def ellipsize(text: str, limit: int) -> str:
    """Shorten the middle of long names while keeping the ending visible."""
    if len(text) <= limit:
        return text
    keep = max(6, limit // 3)
    return text[: limit - keep - 1] + "\u2026" + text[-keep:]


def ratio_text(w: int, h: int) -> str:
    g = math.gcd(w, h) or 1
    a, b = w // g, h // g
    if a <= 32 and b <= 32:
        return f"{a} : {b}"
    return f"{w / h:.3f} : 1"


def has_alpha(im: Image.Image) -> bool:
    return im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info


def normalize(im: Image.Image) -> Image.Image:
    """Return an 8-bit RGB / RGBA copy that the editor can work with."""
    im.load()
    target = "RGBA" if has_alpha(im) else "RGB"
    try:
        return im.convert(target)
    except ValueError as exc:
        raise ValueError(f"unsupported colour mode ({im.mode})") from exc


def make_thumb(im: Image.Image, box: int = 88) -> Image.Image:
    """Create a small, independent thumbnail without enlarging the source."""
    thumb = im.copy()
    thumb.thumbnail((box, box), RS.BILINEAR)
    return thumb


def load_png_preview(path: str) -> dict:
    """Read PNG metadata and a tiny thumbnail without retaining a full-size copy."""
    with Image.open(path) as im:
        if im.format != "PNG":
            raise ValueError("not a PNG file")
        original_size = im.size
        metadata = {
            "meta_size": original_size,
            "orig_mode": im.mode,
            "dpi": im.info.get("dpi"),
            "has_alpha": has_alpha(im),
        }
        # Pillow reduces the image in-place; only the small preview is converted
        # to the editor's RGB/RGBA working modes. The original is decoded lazily.
        im.thumbnail((88, 88), RS.BILINEAR)
        metadata["thumb"] = normalize(im)
        return metadata


def load_png_pixels(path: str) -> Image.Image:
    """Load one PNG into the editor's normalized working mode."""
    with Image.open(path) as im:
        if im.format != "PNG":
            raise ValueError("not a PNG file")
        return normalize(im)


def pick_font(root: tk.Misc) -> str:
    wanted = ("Inter", "Segoe UI Variable Text", "Segoe UI", "SF Pro Text",
              "Helvetica Neue", "Noto Sans", "DejaVu Sans")
    have = set(tkfont.families(root))
    for name in wanted:
        if name in have:
            return name
    return tkfont.nametofont("TkDefaultFont").actual("family")


def cursor_for(name: str) -> str:
    if sys.platform.startswith("win"):
        table = {"nw": "size_nw_se", "se": "size_nw_se", "ne": "size_ne_sw", "sw": "size_ne_sw",
                 "n": "size_ns", "s": "size_ns", "e": "size_we", "w": "size_we",
                 "move": "fleur", "new": "crosshair"}
    elif sys.platform == "darwin":
        table = {"nw": "crosshair", "se": "crosshair", "ne": "crosshair", "sw": "crosshair",
                 "n": "resizeupdown", "s": "resizeupdown", "e": "resizeleftright",
                 "w": "resizeleftright", "move": "fleur", "new": "crosshair"}
    else:
        table = {"nw": "top_left_corner", "se": "bottom_right_corner",
                 "ne": "top_right_corner", "sw": "bottom_left_corner",
                 "n": "top_side", "s": "bottom_side", "e": "right_side", "w": "left_side",
                 "move": "fleur", "new": "crosshair"}
    return table.get(name, "arrow")


def save_png(im: Image.Image, dest: str, dpi=None) -> None:
    """Write PNG atomically (temp file first, then replace)."""
    tmp = f"{dest}.{os.getpid()}.{threading.get_ident()}.part"
    kwargs = {"format": "PNG", "compress_level": 6}
    if dpi:
        kwargs["dpi"] = dpi
    try:
        im.save(tmp, **kwargs)
        os.replace(tmp, dest)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def unique_path(path: str) -> str:
    """name.png -> name_copy.png -> name_copy2.png ... (never overwrites)."""
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    cand, n = f"{stem}_copy{ext}", 2
    while os.path.exists(cand):
        cand = f"{stem}_copy{n}{ext}"
        n += 1
    return cand


def validate_stem(stem: str) -> Optional[str]:
    if not stem:
        return "File name cannot be empty."
    if re.search(r'[<>:"/\\|?*\x00-\x1f]', stem):
        return 'A file name cannot contain  < > : " / \\ | ? *'
    if stem.endswith((".", " ")):
        return "A file name cannot end with a dot or a space."
    if stem.upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                        *(f"LPT{i}" for i in range(1, 10))}:
        return "That name is reserved by the operating system."
    return None


# --------------------------------------------------------------------------- #
#  Data model
# --------------------------------------------------------------------------- #
class ImageItem:
    """One imported PNG plus its undo history (kept in memory until saved)."""

    _counter = itertools.count(1)

    def __init__(self, path: str):
        self.path = path
        self.history: List[Image.Image] = []
        self.hidx = 0
        self.saved_idx = 0
        self.rev = next(self._counter)       # changes whenever the pixels change
        self.checked = tk.BooleanVar(value=True)
        self.meta_size = (0, 0)
        self.orig_mode = ""
        self.dpi = None
        self.has_alpha = False
        self.thumb: Optional[Image.Image] = None
        self.ui: Dict[str, object] = {}
        self.loading = False

    # -- loading ---------------------------------------------------------- #
    @classmethod
    def from_path(cls, path: str) -> "ImageItem":
        """Synchronous convenience constructor; bulk import uses a worker."""
        item = cls(path)
        preview = load_png_preview(path)
        item.meta_size = preview["meta_size"]
        item.orig_mode = preview["orig_mode"]
        item.dpi = preview["dpi"]
        item.has_alpha = preview["has_alpha"]
        item.thumb = preview["thumb"]
        return item

    def ensure_loaded(self) -> None:
        if not self.history:
            with Image.open(self.path) as im:
                self.history = [normalize(im)]
            self.hidx = 0
            self.saved_idx = 0

    # -- state ------------------------------------------------------------ #
    @property
    def image(self) -> Image.Image:
        self.ensure_loaded()
        return self.history[self.hidx]

    @property
    def size(self) -> Tuple[int, int]:
        return self.history[self.hidx].size if self.history else self.meta_size

    @property
    def original_size(self) -> Tuple[int, int]:
        return self.history[0].size if self.history else self.meta_size

    @property
    def dirty(self) -> bool:
        return bool(self.history) and self.hidx != self.saved_idx

    @property
    def can_undo(self) -> bool:
        return self.hidx > 0

    @property
    def can_redo(self) -> bool:
        return self.hidx < len(self.history) - 1

    @property
    def name(self) -> str:
        return os.path.basename(self.path)

    def push(self, img: Image.Image) -> None:
        self.ensure_loaded()
        del self.history[self.hidx + 1:]
        if self.saved_idx > self.hidx:
            self.saved_idx = -1
        self.history.append(img)
        self.hidx += 1
        if len(self.history) > MAX_HISTORY:      # keep the original, drop the oldest edit
            del self.history[1]
            self.hidx -= 1
            if self.saved_idx == 1:
                self.saved_idx = -1
            elif self.saved_idx > 1:
                self.saved_idx -= 1
        self.rev = next(self._counter)

    def undo(self) -> bool:
        if self.can_undo:
            self.hidx -= 1
            self.rev = next(self._counter)
            return True
        return False

    def redo(self) -> bool:
        if self.can_redo:
            self.hidx += 1
            self.rev = next(self._counter)
            return True
        return False

    def revert(self) -> bool:
        if self.history and self.history[self.hidx] is not self.history[0]:
            self.push(self.history[0])
            return True
        return False


# --------------------------------------------------------------------------- #
#  Widget factories (keeps the layout code readable)
# --------------------------------------------------------------------------- #
FONT_FAMILY = "TkDefaultFont"


def F(size: int = 13, weight: str = "normal") -> ctk.CTkFont:
    return ctk.CTkFont(family=FONT_FAMILY, size=size, weight=weight)


def make_button(parent, text, command, kind="secondary", width=None, height=34, **kw):
    styles = {
        "primary": dict(fg_color=C_ACCENT, hover_color=C_ACCENT_H, text_color=C_ON_ACCENT),
        "danger": dict(fg_color=C_DANGER, hover_color=C_DANGER_H, text_color="#FFFFFF"),
        "secondary": dict(fg_color=C_CARD, hover_color=C_HOVER, text_color=C_TEXT,
                          border_width=1, border_color=C_BORDER),
        "ghost": dict(fg_color="transparent", hover_color=C_HOVER, text_color=C_TEXT),
    }
    opts = dict(styles[kind])
    opts.update(kw)
    if width:
        opts["width"] = width
    weight = "bold" if kind in ("primary", "danger") else "normal"
    return ctk.CTkButton(parent, text=text, command=command, height=height, corner_radius=8,
                         font=F(13, weight), text_color_disabled=C_MUTED, **opts)


def make_entry(parent, var, width=90, justify="left"):
    return ctk.CTkEntry(parent, textvariable=var, width=width, height=32, corner_radius=8,
                        fg_color=C_CARD, border_color=C_BORDER, text_color=C_TEXT,
                        font=F(13), justify=justify)


def make_menu(parent, values, command=None):
    return ctk.CTkOptionMenu(parent, values=values, command=command, height=32, corner_radius=8,
                             font=F(13), dropdown_font=F(13), fg_color=C_CARD,
                             button_color=C_CARD, button_hover_color=C_HOVER,
                             text_color=C_TEXT, dropdown_fg_color=C_PANEL,
                             dropdown_text_color=C_TEXT, dropdown_hover_color=C_HOVER,
                             anchor="w")


def make_label(parent, text, muted=False, size=13, weight="normal", **kw):
    return ctk.CTkLabel(parent, text=text, font=F(size, weight), anchor="w",
                        text_color=C_MUTED if muted else C_TEXT, **kw)


def section_label(parent, text):
    return make_label(parent, text, muted=True, size=12, weight="bold")


# --------------------------------------------------------------------------- #
#  Main application
# --------------------------------------------------------------------------- #
class PNGStudio(ctk.CTk):
    def __init__(self):
        super().__init__()
        global FONT_FAMILY
        FONT_FAMILY = pick_font(self)

        self.title(f"{APP_NAME}  -  crop, resize & rename PNG images")
        self.geometry("1400x860")
        self.minsize(1180, 740)
        self.configure(fg_color=C_BG)

        # data
        self.items: List[ImageItem] = []
        self.current: Optional[ImageItem] = None

        # Background work is deliberately isolated from Tk. Worker threads only
        # handle Pillow/file operations; every widget update is performed by the
        # main thread while draining this queue.
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="PNGStudio")
        self._worker_queue = queue.Queue()
        self._task_ids = itertools.count(1)
        self._busy_token = None
        self._operation_busy = False
        self._pending_paths = set()
        self._closing = False
        self._worker_poll_job = None

        # canvas / view state
        self.zoom = 1.0
        self.ox = 0.0
        self.oy = 0.0
        self._photo = None
        self._base_photo = None
        self._base: Optional[Image.Image] = None
        self._dark: Optional[Image.Image] = None
        self._cache_key = None
        self._checker_key = None
        self._checker_img: Optional[Image.Image] = None
        self._resize_job = None
        self._render_job = None
        self._paint_job = None
        self._canvas_image_id = None
        self._last_coord_text = None
        self._cursor = ""

        # crop state
        self.crop_active = True
        self.sel: Optional[List[float]] = None       # [x0, y0, x1, y1] in image pixels
        self._drag: Optional[dict] = None
        self._crop_busy = False
        self.crop_vars = {k: tk.StringVar() for k in "xywh"}

        # resize state
        self.rs_w = tk.StringVar()
        self.rs_h = tk.StringVar()
        self.rs_pct = tk.DoubleVar(value=100)
        self.rs_lock = tk.BooleanVar(value=True)
        self._rs_last = "w"
        self._rs_touched = False
        self._rs_busy = False

        # rename state
        self.rn_var = tk.StringVar()
        self.br_base = tk.StringVar(value="image")
        self.br_start = tk.StringVar(value="1")

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)

        self._build_topbar()
        self._build_sidebar()
        self._build_center()
        self._build_right_panel()
        self._build_statusbar()
        self._bind_shortcuts()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self._apply_canvas_theme()
        self._refresh_all()
        self.set_status("Ready. Import some PNG files to get started (Ctrl+O).")
        self._worker_poll_job = self.after(40, self._poll_background_tasks)

    # ================================================================== #
    #  UI construction
    # ================================================================== #
    def _build_topbar(self):
        bar = ctk.CTkFrame(self, fg_color=C_PANEL, corner_radius=0, height=60)
        bar.grid(row=0, column=0, columnspan=3, sticky="ew")
        bar.pack_propagate(False)

        brand = ctk.CTkFrame(bar, fg_color="transparent")
        brand.pack(side="left", padx=(18, 14))
        ctk.CTkLabel(brand, text="PNG", width=46, height=30, corner_radius=8, fg_color=C_ACCENT,
                     text_color=C_ON_ACCENT, font=F(15, "bold")).pack(side="left")
        ctk.CTkLabel(brand, text="Studio", font=F(18, "bold"), text_color=C_TEXT).pack(
            side="left", padx=(8, 0))

        def sep():
            ctk.CTkFrame(bar, width=1, height=28, fg_color=C_BORDER).pack(side="left", padx=12)

        sep()
        self.btn_import = make_button(bar, "Import PNGs", self.import_images, "primary", width=116)
        self.btn_import.pack(side="left", padx=(0, 6))
        self.btn_save = make_button(bar, "Save", self.save_current, width=76)
        self.btn_save.pack(side="left", padx=3)
        self.btn_copy = make_button(bar, "Save a copy", self.save_copy, width=104)
        self.btn_copy.pack(side="left", padx=3)
        sep()
        self.btn_undo = make_button(bar, "Undo", self.undo, "ghost", width=64)
        self.btn_undo.pack(side="left", padx=2)
        self.btn_redo = make_button(bar, "Redo", self.redo, "ghost", width=64)
        self.btn_redo.pack(side="left", padx=2)
        self.btn_revert = make_button(bar, "Revert", self.revert, "ghost", width=70)
        self.btn_revert.pack(side="left", padx=2)

        self.theme_switch = ctk.CTkSwitch(
            bar, text="Dark", font=F(13), text_color=C_TEXT, progress_color=C_ACCENT,
            button_color=C_TEXT, button_hover_color=C_MUTED, command=self._toggle_theme)
        self.theme_switch.select()
        self.theme_switch.pack(side="right", padx=20)

    def _build_sidebar(self):
        side = ctk.CTkFrame(self, fg_color=C_PANEL, corner_radius=0, width=304)
        side.grid(row=1, column=0, sticky="nsew", padx=(0, 1))
        side.grid_propagate(False)
        side.grid_rowconfigure(2, weight=1)
        side.grid_columnconfigure(0, weight=1)

        head = ctk.CTkFrame(side, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=14, pady=(14, 2))
        make_label(head, "Images", size=16, weight="bold").pack(side="left")
        self.lbl_count = make_label(head, "", muted=True, size=12)
        self.lbl_count.pack(side="right")

        tools = ctk.CTkFrame(side, fg_color="transparent")
        tools.grid(row=1, column=0, sticky="ew", padx=10, pady=(4, 6))
        make_button(tools, "Check all", lambda: self._check_all(True), "ghost", 84, 28,
                    ).pack(side="left", padx=2)
        make_button(tools, "Uncheck all", lambda: self._check_all(False), "ghost", 90, 28,
                    ).pack(side="left", padx=2)
        self.btn_remove = make_button(tools, "Remove", self.remove_checked, "ghost", 70, 28)
        self.btn_remove.pack(side="right", padx=2)

        self.list_frame = ctk.CTkScrollableFrame(
            side, fg_color="transparent", corner_radius=0,
            scrollbar_button_color=C_PANEL, scrollbar_button_hover_color=C_BORDER)
        self.list_frame.grid(row=2, column=0, sticky="nsew", padx=(6, 2))

        self.lbl_empty_list = make_label(
            self.list_frame, "No images yet.\nUse Import PNGs to add some.", muted=True,
            justify="center")
        self.lbl_empty_list.configure(anchor="center")
        self.lbl_empty_list.pack(pady=40)

        foot = ctk.CTkFrame(side, fg_color="transparent")
        foot.grid(row=3, column=0, sticky="ew", padx=12, pady=12)
        foot.grid_columnconfigure((0, 1), weight=1)
        self.btn_save_checked = make_button(foot, "Save checked", self.save_checked)
        self.btn_save_checked.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.btn_export = make_button(foot, "Export checked", self.export_checked)
        self.btn_export.grid(row=0, column=1, sticky="ew", padx=(4, 0))

    def _build_center(self):
        center = ctk.CTkFrame(self, fg_color="transparent")
        center.grid(row=1, column=1, sticky="nsew", padx=12, pady=(10, 8))
        center.grid_rowconfigure(1, weight=1)
        center.grid_columnconfigure(0, weight=1)

        tb = ctk.CTkFrame(center, fg_color="transparent")
        tb.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        make_button(tb, "\u2212", lambda: self._zoom_center(1 / 1.25), width=34, height=30).pack(side="left")
        self.lbl_zoom = make_label(tb, "100%", size=13, weight="bold", width=58)
        self.lbl_zoom.configure(anchor="center")
        self.lbl_zoom.pack(side="left")
        make_button(tb, "+", lambda: self._zoom_center(1.25), width=34, height=30).pack(side="left")
        make_button(tb, "Fit", self.fit_view, width=50, height=30).pack(side="left", padx=(10, 4))
        make_button(tb, "100%", self.zoom_actual, width=56, height=30).pack(side="left")
        make_label(tb, "Scroll to zoom  \u2022  right-drag to pan", muted=True, size=12).pack(side="right")

        holder = ctk.CTkFrame(center, fg_color=C_PANEL, corner_radius=14, border_width=1,
                              border_color=C_BORDER)
        holder.grid(row=1, column=0, sticky="nsew")
        holder.grid_rowconfigure(0, weight=1)
        holder.grid_columnconfigure(0, weight=1)

        self.canvas = tk.Canvas(holder, highlightthickness=0, bd=0, cursor="arrow")
        self.canvas.grid(row=0, column=0, sticky="nsew", padx=3, pady=3)
        c = self.canvas
        c.bind("<Configure>", self._on_canvas_resize)
        c.bind("<ButtonPress-1>", self._on_press)
        c.bind("<B1-Motion>", self._on_drag)
        c.bind("<ButtonRelease-1>", self._on_release)
        c.bind("<Motion>", self._on_motion)
        for b in (2, 3):
            c.bind(f"<ButtonPress-{b}>", self._start_pan)
            c.bind(f"<B{b}-Motion>", self._on_drag)
            c.bind(f"<ButtonRelease-{b}>", self._on_release)
        c.bind("<MouseWheel>", self._on_wheel)
        c.bind("<Button-4>", lambda e: self._zoom_at(e.x, e.y, 1.12))
        c.bind("<Button-5>", lambda e: self._zoom_at(e.x, e.y, 1 / 1.12))

    def _build_right_panel(self):
        right = ctk.CTkScrollableFrame(
            self, fg_color=C_PANEL, corner_radius=0, width=322,
            scrollbar_button_color=C_PANEL, scrollbar_button_hover_color=C_BORDER)
        right.grid(row=1, column=2, sticky="nsew", padx=(1, 0))

        self.tabs = ctk.CTkTabview(
            right, width=312, height=392, corner_radius=12, command=self._on_tab_change,
            fg_color=C_PANEL, segmented_button_fg_color=C_CARD,
            segmented_button_selected_color=C_SEG,
            segmented_button_selected_hover_color=C_SEG_H,
            segmented_button_unselected_color=C_CARD,
            segmented_button_unselected_hover_color=C_HOVER,
            text_color=C_TEXT)
        self.tabs.pack(fill="x", pady=(6, 8))
        for name in ("Crop", "Resize", "Rename"):
            self.tabs.add(name)
        self.tabs._segmented_button.configure(font=F(13, "bold"))
        self._build_crop_tab(self.tabs.tab("Crop"))
        self._build_resize_tab(self.tabs.tab("Resize"))
        self._build_rename_tab(self.tabs.tab("Rename"))
        self._build_details(right)

    # ---- crop tab ---------------------------------------------------- #
    def _build_crop_tab(self, tab):
        tab.grid_columnconfigure((0, 1), weight=1)
        section_label(tab, "Aspect ratio").grid(row=0, column=0, columnspan=2, sticky="w", pady=(6, 4))
        self.ratio_menu = make_menu(tab, list(RATIOS), self._on_ratio_change)
        self.ratio_menu.grid(row=1, column=0, columnspan=2, sticky="ew")

        section_label(tab, "Selection in pixels").grid(row=2, column=0, columnspan=2, sticky="w",
                                                      pady=(16, 4))
        for i, (key, text) in enumerate((("x", "X"), ("y", "Y"), ("w", "Width"), ("h", "Height"))):
            cell = ctk.CTkFrame(tab, fg_color="transparent")
            cell.grid(row=3 + i // 2, column=i % 2, sticky="ew", pady=3,
                      padx=(0, 6) if i % 2 == 0 else (6, 0))
            make_label(cell, text, muted=True, size=12).pack(anchor="w")
            ent = make_entry(cell, self.crop_vars[key], width=130)
            ent.pack(fill="x")
            ent.bind("<Return>", self._on_crop_entry)
            ent.bind("<FocusOut>", self._on_crop_entry)

        row = ctk.CTkFrame(tab, fg_color="transparent")
        row.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(14, 8))
        row.grid_columnconfigure((0, 1), weight=1)
        make_button(row, "Select all", self.select_all_crop).grid(row=0, column=0, sticky="ew", padx=(0, 4))
        make_button(row, "Clear", self.clear_selection).grid(row=0, column=1, sticky="ew", padx=(4, 0))

        self.btn_apply_crop = make_button(tab, "Apply crop", self.apply_crop, "primary", height=38)
        self.btn_apply_crop.grid(row=6, column=0, columnspan=2, sticky="ew")
        make_label(tab, "Drag on the preview to select an area, adjust it with the handles, then apply.",
                   muted=True, size=12, wraplength=262, justify="left").grid(
            row=7, column=0, columnspan=2, sticky="w", pady=(10, 0))

    # ---- resize tab -------------------------------------------------- #
    def _build_resize_tab(self, tab):
        tab.grid_columnconfigure((0, 1), weight=1)
        self.rs_mode = ctk.CTkSegmentedButton(
            tab, values=["Pixels", "Percent"], command=self._on_rs_mode, font=F(13),
            selected_color=C_SEG, selected_hover_color=C_SEG_H,
            unselected_color=C_CARD, unselected_hover_color=C_HOVER, fg_color=C_CARD,
            text_color=C_TEXT)
        self.rs_mode.set("Pixels")
        self.rs_mode.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(6, 10))

        # pixels block
        self.px_block = ctk.CTkFrame(tab, fg_color="transparent")
        self.px_block.grid(row=1, column=0, columnspan=2, sticky="ew")
        self.px_block.grid_columnconfigure((0, 1), weight=1)
        for i, (text, var) in enumerate((("Width (px)", self.rs_w), ("Height (px)", self.rs_h))):
            cell = ctk.CTkFrame(self.px_block, fg_color="transparent")
            cell.grid(row=0, column=i, sticky="ew", padx=(0, 6) if i == 0 else (6, 0))
            make_label(cell, text, muted=True, size=12).pack(anchor="w")
            make_entry(cell, var, width=130).pack(fill="x")
        self.rs_w.trace_add("write", lambda *_: self._on_rs_edit("w"))
        self.rs_h.trace_add("write", lambda *_: self._on_rs_edit("h"))
        self.chk_lock = ctk.CTkCheckBox(
            self.px_block, text="Lock aspect ratio", variable=self.rs_lock, font=F(13),
            text_color=C_TEXT, fg_color=C_ACCENT, hover_color=C_ACCENT_H,
            checkmark_color=C_ON_ACCENT, border_color=C_MUTED, corner_radius=5,
            command=self._on_lock_toggle)
        self.chk_lock.grid(row=1, column=0, sticky="w", pady=(10, 0))
        make_button(self.px_block, "Use image size", self._rs_reset, "ghost", width=110,
                    height=28).grid(row=1, column=1, sticky="e", pady=(10, 0))

        # percent block (hidden until selected)
        self.pct_block = ctk.CTkFrame(tab, fg_color="transparent")
        self.pct_block.grid_columnconfigure(0, weight=1)
        self.lbl_pct = make_label(self.pct_block, "100%", size=22, weight="bold")
        self.lbl_pct.grid(row=0, column=0, sticky="w")
        self.sld_pct = ctk.CTkSlider(
            self.pct_block, from_=5, to=400, number_of_steps=395, variable=self.rs_pct,
            command=self._on_pct, progress_color=C_ACCENT, button_color=C_ACCENT,
            button_hover_color=C_ACCENT_H, fg_color=C_CARD)
        self.sld_pct.grid(row=1, column=0, sticky="ew", pady=(6, 0))

        section_label(tab, "Resampling").grid(row=2, column=0, columnspan=2, sticky="w", pady=(16, 4))
        self.rs_filter = make_menu(tab, list(FILTERS))
        self.rs_filter.grid(row=3, column=0, columnspan=2, sticky="ew")

        section_label(tab, "Apply to").grid(row=4, column=0, columnspan=2, sticky="w", pady=(14, 4))
        self.rs_scope = ctk.CTkSegmentedButton(
            tab, values=["This image", "All checked"], font=F(13), command=lambda _: self._rs_update_preview(),
            selected_color=C_SEG, selected_hover_color=C_SEG_H, unselected_color=C_CARD,
            unselected_hover_color=C_HOVER, fg_color=C_CARD, text_color=C_TEXT)
        self.rs_scope.set("This image")
        self.rs_scope.grid(row=5, column=0, columnspan=2, sticky="ew")

        self.btn_apply_resize = make_button(tab, "Apply resize", self.apply_resize, "primary", height=38)
        self.btn_apply_resize.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(14, 0))
        self.lbl_rs_info = make_label(tab, "", muted=True, size=12, wraplength=262, justify="left")
        self.lbl_rs_info.grid(row=7, column=0, columnspan=2, sticky="w", pady=(8, 0))

    # ---- rename tab -------------------------------------------------- #
    def _build_rename_tab(self, tab):
        tab.grid_columnconfigure(0, weight=1)
        section_label(tab, "File name").grid(row=0, column=0, sticky="w", pady=(6, 4))
        line = ctk.CTkFrame(tab, fg_color="transparent")
        line.grid(row=1, column=0, sticky="ew")
        line.grid_columnconfigure(0, weight=1)
        ent = make_entry(line, self.rn_var, width=200)
        ent.grid(row=0, column=0, sticky="ew")
        ent.bind("<Return>", lambda e: self.rename_current())
        make_label(line, ".png", muted=True).grid(row=0, column=1, padx=(8, 0))
        self.btn_rename = make_button(tab, "Rename file", self.rename_current, "primary")
        self.btn_rename.grid(row=2, column=0, sticky="ew", pady=(10, 0))

        ctk.CTkFrame(tab, height=1, fg_color=C_BORDER).grid(row=3, column=0, sticky="ew", pady=18)

        section_label(tab, "Batch rename (checked images)").grid(row=4, column=0, sticky="w", pady=(0, 4))
        grid = ctk.CTkFrame(tab, fg_color="transparent")
        grid.grid(row=5, column=0, sticky="ew")
        grid.grid_columnconfigure(0, weight=1)
        cell1 = ctk.CTkFrame(grid, fg_color="transparent")
        cell1.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        make_label(cell1, "Base name", muted=True, size=12).pack(anchor="w")
        make_entry(cell1, self.br_base, width=150).pack(fill="x")
        cell2 = ctk.CTkFrame(grid, fg_color="transparent")
        cell2.grid(row=0, column=1, padx=(6, 0))
        make_label(cell2, "Start at", muted=True, size=12).pack(anchor="w")
        make_entry(cell2, self.br_start, width=70, justify="center").pack()
        self.br_base.trace_add("write", lambda *_: self._update_batch_preview())
        self.br_start.trace_add("write", lambda *_: self._update_batch_preview())
        self.lbl_br_preview = make_label(tab, "", muted=True, size=12, wraplength=262, justify="left")
        self.lbl_br_preview.grid(row=6, column=0, sticky="w", pady=(8, 0))
        self.btn_batch_rename = make_button(tab, "Rename checked files", self.batch_rename)
        self.btn_batch_rename.grid(row=7, column=0, sticky="ew", pady=(10, 0))

    # ---- details ------------------------------------------------------ #
    def _build_details(self, parent):
        card = ctk.CTkFrame(parent, fg_color=C_CARD, corner_radius=12, border_width=1,
                            border_color=C_BORDER)
        card.pack(fill="x", pady=(0, 10))
        card.grid_columnconfigure(1, weight=1)
        make_label(card, "Details", size=15, weight="bold").grid(
            row=0, column=0, columnspan=2, sticky="w", padx=14, pady=(12, 6))
        self.detail_vals: Dict[str, ctk.CTkLabel] = {}
        for r, (text, key) in enumerate(DETAIL_ROWS, start=1):
            make_label(card, text, muted=True, size=12, width=84, height=24).grid(
                row=r, column=0, sticky="nw", padx=(14, 4), pady=0)
            val = make_label(card, "\u2014", size=12, width=196, height=24)
            val.grid(row=r, column=1, sticky="nw", padx=(0, 10), pady=0)
            self.detail_vals[key] = val
        ctk.CTkFrame(card, width=1, height=8, fg_color="transparent").grid(row=len(DETAIL_ROWS) + 1, column=0)

    def _build_statusbar(self):
        bar = ctk.CTkFrame(self, fg_color=C_PANEL, corner_radius=0, height=30)
        bar.grid(row=2, column=0, columnspan=3, sticky="ew")
        bar.pack_propagate(False)
        self.lbl_status = make_label(bar, "", size=12)
        self.lbl_status.pack(side="left", padx=16)
        self.lbl_coords = make_label(bar, "", muted=True, size=12, width=150)
        self.lbl_coords.configure(anchor="e")
        self.lbl_coords.pack(side="right", padx=16)
        self.progress = ctk.CTkProgressBar(bar, width=160, height=8, progress_color=C_ACCENT,
                                           fg_color=C_CARD)
        self.progress.set(0)

    def _bind_shortcuts(self):
        self.bind("<Control-o>", lambda e: self.import_images())
        self.bind("<Control-s>", lambda e: self.save_current())
        self.bind("<Control-S>", lambda e: self.save_copy())
        self.bind("<Control-z>", lambda e: self.undo())
        self.bind("<Control-y>", lambda e: self.redo())
        self.bind("<Control-Z>", lambda e: self.redo())
        self.bind("<Control-0>", lambda e: self.fit_view())
        self.bind("<Return>", lambda e: None if self._typing() else self.apply_crop_if_active())
        self.bind("<Escape>", lambda e: self.clear_selection())
        self.bind("<Delete>", lambda e: None if self._typing() else self.remove_current())

    def _typing(self) -> bool:
        try:
            return isinstance(self.focus_get(), (tk.Entry, tk.Text))
        except Exception:
            return False

    # ================================================================== #
    #  Status helpers
    # ================================================================== #
    def set_status(self, text: str, level: str = "info"):
        colour = {"info": C_MUTED, "ok": C_OK, "warn": C_WARN, "error": C_ERR}[level]
        self.lbl_status.configure(text=text, text_color=colour)

    def _progress_show(self):
        self.progress.set(0)
        self.progress.pack(side="right", padx=8)

    def _progress_set(self, value: float):
        # The normal Tk event loop paints this update; update_idletasks() here
        # would add extra nested event processing during batch operations.
        self.progress.set(clamp(float(value), 0.0, 1.0))

    def _progress_hide(self):
        self.progress.pack_forget()

    def _submit_background(self, label, worker, on_success, on_error=None,
                           *, busy=False, progress=False):
        """Submit Pillow/file work and deliver its result safely on the GUI thread.

        worker receives a progress callback and MUST NOT access Tk widgets.
        """
        if self._closing:
            return None
        if busy and self._operation_busy:
            self.set_status("Another operation is still running. Please wait for it to finish.", "warn")
            return None

        token = next(self._task_ids)
        if busy:
            self._operation_busy = True
            self._busy_token = token
            self._update_buttons()
        if progress:
            self._progress_show()

        last_reported = [0.0]

        def report(value):
            value = clamp(float(value), 0.0, 1.0)
            # Cap queued progress messages for very large batches.
            if value >= 1.0 or value - last_reported[0] >= 0.01:
                last_reported[0] = value
                self._worker_queue.put(("progress", token, value))

        try:
            future = self._executor.submit(worker, report)
        except Exception:
            if busy:
                self._operation_busy = False
                self._busy_token = None
                self._update_buttons()
            if progress:
                self._progress_hide()
            raise

        def finished(done_future):
            # Future callbacks may run on worker threads. Queue only; never call Tk.
            self._worker_queue.put(("done", token, done_future, on_success, on_error,
                                    label, busy, progress))

        future.add_done_callback(finished)
        return token

    def _poll_background_tasks(self):
        if self._closing:
            return
        try:
            while True:
                event = self._worker_queue.get_nowait()
                if event[0] == "progress":
                    _, token, value = event
                    if token == self._busy_token:
                        self._progress_set(value)
                    continue

                _, token, future, on_success, on_error, label, busy, progress = event
                if busy and token == self._busy_token:
                    self._busy_token = None
                    self._operation_busy = False
                    if progress:
                        self._progress_hide()
                    self._update_buttons()
                try:
                    result = future.result()
                except Exception as exc:  # worker exception, now safely on GUI thread
                    if on_error:
                        on_error(exc)
                    else:
                        self.set_status(f"{label} failed: {exc}", "error")
                        messagebox.showerror(f"{label} failed", str(exc))
                else:
                    try:
                        on_success(result)
                    except Exception as exc:  # protect the queue pump from callback bugs
                        self.set_status(f"{label} completed but the UI update failed: {exc}", "error")
                        messagebox.showerror(f"{label} result error", str(exc))
        except queue.Empty:
            pass
        if not self._closing:
            self._worker_poll_job = self.after(40, self._poll_background_tasks)

    def _load_item_async(self, item: ImageItem):
        if item.loading or item.history or item not in self.items:
            return
        item.loading = True
        path = item.path

        def worker(_report):
            return load_png_pixels(path)

        def success(image):
            item.loading = False
            if item in self.items and not item.history:
                item.history = [image]
                item.hidx = 0
                item.saved_idx = 0
            if self.current is item:
                self._rs_on_image_change()
                self._refresh_all(fit=True)
                self.set_status(f"Loaded {item.name}.", "ok")

        def failure(exc):
            item.loading = False
            if self.current is item:
                self.set_status(f"Could not load {item.name}.", "error")
                messagebox.showerror("Cannot open image", f"{item.name}\n\n{exc}")

        self._submit_background(f"Loading {item.name}", worker, success, failure)

    # ================================================================== #
    #  Importing & list management
    # ================================================================== #
    def import_images(self):
        paths = filedialog.askopenfilenames(
            title="Import PNG images", filetypes=[("PNG images", "*.png"), ("All files", "*.*")])
        if paths:
            self.add_files(paths)

    def add_files(self, paths):
        known = {os.path.normcase(os.path.abspath(i.path)) for i in self.items}
        candidates = []
        for path in paths:
            absolute = os.path.abspath(path)
            key = os.path.normcase(absolute)
            if key not in known and key not in self._pending_paths:
                known.add(key)
                self._pending_paths.add(key)
                candidates.append(absolute)
        if not candidates:
            self.set_status("Those images are already in the list or are being imported.", "warn")
            return

        def worker(report):
            loaded, problems = [], []
            total = len(candidates)
            for index, path in enumerate(candidates, 1):
                try:
                    loaded.append((path, load_png_preview(path)))
                except Exception as exc:  # noqa: BLE001
                    problems.append(f"{os.path.basename(path)}: {exc}")
                report(index / total)
            return loaded, problems

        def success(result):
            loaded, problems = result
            for path in candidates:
                self._pending_paths.discard(os.path.normcase(path))
            added = []
            existing = {os.path.normcase(os.path.abspath(i.path)) for i in self.items}
            for path, preview in loaded:
                if os.path.normcase(os.path.abspath(path)) in existing:
                    continue
                item = ImageItem(path)  # Tk BooleanVar is created only on the GUI thread.
                item.meta_size = preview["meta_size"]
                item.orig_mode = preview["orig_mode"]
                item.dpi = preview["dpi"]
                item.has_alpha = preview["has_alpha"]
                item.thumb = preview["thumb"]
                self.items.append(item)
                self._make_row(item)
                added.append(item)
            self._update_counts()
            if added:
                self.select_item(added[0])
                self.set_status(f"Imported {len(added)} image{'s' if len(added) != 1 else ''}.", "ok")
            elif not problems:
                self.set_status("Those images are already in the list.", "warn")
            if problems:
                messagebox.showwarning(
                    "Some files were skipped",
                    "These files could not be imported:\n\n" + "\n".join(problems[:12]))

        def failure(exc):
            for path in candidates:
                self._pending_paths.discard(os.path.normcase(path))
            self.set_status(f"Import failed: {exc}", "error")
            messagebox.showerror("Import failed", str(exc))

        self.set_status(f"Importing {len(candidates)} image{'s' if len(candidates) != 1 else ''}...", "info")
        token = self._submit_background("Import", worker, success, failure,
                                        busy=True, progress=len(candidates) > 1)
        if token is None:
            for path in candidates:
                self._pending_paths.discard(os.path.normcase(path))

    def _make_row(self, item: ImageItem):
        self.lbl_empty_list.pack_forget()
        row = ctk.CTkFrame(self.list_frame, fg_color="transparent", corner_radius=10)
        row.pack(fill="x", padx=4, pady=2)
        row.grid_columnconfigure(2, weight=1)

        chk = ctk.CTkCheckBox(
            row, text="", width=24, checkbox_width=18, checkbox_height=18, corner_radius=5,
            border_width=2, fg_color=C_ACCENT, hover_color=C_ACCENT_H, checkmark_color=C_ON_ACCENT,
            border_color=C_MUTED, variable=item.checked, command=self._update_counts)
        chk.grid(row=0, column=0, rowspan=2, padx=(8, 2), pady=8)
        thumb = ctk.CTkLabel(row, text="", width=46, height=46)
        thumb.grid(row=0, column=1, rowspan=2, padx=6, pady=6)
        name = make_label(row, "", size=13, weight="bold")
        name.grid(row=0, column=2, sticky="sw", pady=(8, 0))
        sub = make_label(row, "", muted=True, size=11)
        sub.grid(row=1, column=2, sticky="nw", pady=(0, 8))
        dot = ctk.CTkLabel(row, text="\u25CF", width=14, text_color=C_WARN, font=F(11))
        dot.grid(row=0, column=3, rowspan=2, padx=(0, 10))

        item.ui = {"row": row, "thumb": thumb, "name": name, "sub": sub, "dot": dot, "img": None}
        for w in (row, thumb, name, sub, dot):
            w.bind("<Button-1>", lambda e, it=item: self.select_item(it))
        self._refresh_row(item, rebuild_thumb=False)

    def _refresh_row(self, item: ImageItem, rebuild_thumb: bool = True,
                     thumb: Optional[Image.Image] = None):
        ui = item.ui
        if not ui:
            return
        if thumb is not None:
            item.thumb = thumb
        elif rebuild_thumb and item.history:
            item.thumb = make_thumb(item.image)
        t = item.thumb
        if t is not None:
            s = min(44 / t.width, 44 / t.height)
            ui["img"] = ctk.CTkImage(light_image=t, dark_image=t,
                                     size=(max(1, round(t.width * s)), max(1, round(t.height * s))))
            ui["thumb"].configure(image=ui["img"])
        w, h = item.size
        ui["name"].configure(text=ellipsize(item.name, 22))
        ui["sub"].configure(text=f"{w} \u00D7 {h} px")
        if item.dirty:
            ui["dot"].grid()
        else:
            ui["dot"].grid_remove()

    def _highlight_rows(self):
        for it in self.items:
            if it.ui:
                it.ui["row"].configure(fg_color=C_SELECT if it is self.current else "transparent")

    def _update_counts(self):
        n = len(self.items)
        checked = sum(1 for i in self.items if i.checked.get())
        self.lbl_count.configure(text=f"{n} image{'s' if n != 1 else ''} \u2022 {checked} checked")
        self._rs_update_preview()
        self._update_batch_preview()
        self._update_buttons()

    def _check_all(self, state: bool):
        for it in self.items:
            it.checked.set(state)
        self._update_counts()

    def select_item(self, item: ImageItem):
        if item is self.current:
            return
        self.current = item
        self.sel = None
        self._drag = None
        self._highlight_rows()
        self.rn_var.set(os.path.splitext(item.name)[0])
        self._rs_on_image_change()
        self._sync_crop_entries()
        self._refresh_all(fit=True)
        if not item.history:
            self.set_status(f"Loading {item.name}...", "info")
            self._load_item_async(item)

    def remove_current(self):
        if self.current:
            self._remove_items([self.current])

    def remove_checked(self):
        targets = [i for i in self.items if i.checked.get()]
        if not targets:
            self.set_status("Tick the images you want to remove from the list first.", "warn")
            return
        self._remove_items(targets)

    def _remove_items(self, targets: List[ImageItem]):
        if any(t.dirty for t in targets):
            if not messagebox.askyesno(
                    "Unsaved changes",
                    "Some of these images have unsaved edits.\nRemove them from the list anyway?\n"
                    "(Files on disk are never deleted.)"):
                return
        for t in targets:
            if t.ui:
                t.ui["row"].destroy()
            self.items.remove(t)
        if self.current in targets:
            self.current = self.items[0] if self.items else None
            self.sel = None
            if self.current:
                self.rn_var.set(os.path.splitext(self.current.name)[0])
        if not self.items:
            self.lbl_empty_list.pack(pady=40)
        self._highlight_rows()
        self._rs_on_image_change()
        self._sync_crop_entries()
        self._update_counts()
        self._refresh_all(fit=True)
        if self.current and not self.current.history:
            self._load_item_async(self.current)
        self.set_status(f"Removed {len(targets)} from the list.", "info")

    # ================================================================== #
    #  Refreshing everything that depends on the current image
    # ================================================================== #
    def _refresh_all(self, fit: bool = False):
        self._update_details()
        self._update_buttons()
        self._update_counts_label_only()
        if fit:
            self.after_idle(self.fit_view)
        else:
            self.render()

    def _update_counts_label_only(self):
        n = len(self.items)
        checked = sum(1 for i in self.items if i.checked.get())
        self.lbl_count.configure(text=f"{n} image{'s' if n != 1 else ''} \u2022 {checked} checked")

    def _update_buttons(self):
        it = self.current
        ready = not self._operation_busy
        loaded = bool(it and it.history)
        on = lambda b, flag: b.configure(state="normal" if flag and ready else "disabled")  # noqa: E731
        on(self.btn_import, True)
        on(self.btn_remove, bool(self.items))
        on(self.btn_save, bool(it and it.dirty))
        on(self.btn_copy, bool(it))
        on(self.btn_undo, bool(it and it.can_undo))
        on(self.btn_redo, bool(it and it.can_redo))
        on(self.btn_revert, bool(it and it.hidx > 0))
        on(self.btn_apply_crop, bool(it and loaded and self.sel))
        on(self.btn_apply_resize, bool(self.items))
        on(self.btn_rename, bool(it))
        on(self.btn_batch_rename, bool(self.items))
        on(self.btn_save_checked, bool(self.items))
        on(self.btn_export, bool(self.items))

    def _set_detail(self, key: str, text: str, colour=None):
        lbl = self.detail_vals[key]
        lbl.configure(text=ellipsize(text, 30), text_color=colour or C_TEXT)

    def _update_details(self):
        it = self.current
        if not it:
            for key in self.detail_vals:
                self._set_detail(key, "\u2014")
            return
        w, h = it.size
        ow, oh = it.original_size
        dims = f"{w} \u00D7 {h} px"
        dims += f" (was {ow}\u00D7{oh})" if (w, h) != (ow, oh) else f" \u2022 {w * h / 1_000_000:.2f} MP"
        self._set_detail("name", it.name)
        self._set_detail("folder", os.path.dirname(it.path))
        self._set_detail("dims", dims)
        self._set_detail("ratio", ratio_text(w, h))
        self._set_detail("fmt", f"PNG, {it.orig_mode}" + (", transparent" if it.has_alpha else ""))
        dpi = it.dpi
        self._set_detail("dpi", f"{round(dpi[0])} \u00D7 {round(dpi[1])}" if dpi else "\u2014")
        try:
            self._set_detail("size", human_size(os.path.getsize(it.path)))
            self._set_detail("mtime", datetime.fromtimestamp(os.path.getmtime(it.path))
                             .strftime("%Y-%m-%d  %H:%M"))
        except OSError:
            self._set_detail("size", "\u2014")
            self._set_detail("mtime", "\u2014")
        self._update_selection_detail()
        if it.dirty:
            self._set_detail("status", "Unsaved changes", C_WARN)
        else:
            self._set_detail("status", "Up to date", C_OK)

    def _update_selection_detail(self):
        if self.sel:
            x0, y0, x1, y1 = [int(round(v)) for v in self.sel]
            self._set_detail("sel", f"{x1 - x0} \u00D7 {y1 - y0} px at {x0}, {y0}")
        else:
            self._set_detail("sel", "None")

    # ================================================================== #
    #  Canvas rendering
    # ================================================================== #
    def _apply_canvas_theme(self):
        self.canvas.configure(bg="#12151B" if mode_is_dark() else "#DDE1E8")

    def _canvas_bg_rgb(self):
        return (18, 21, 27) if mode_is_dark() else (221, 225, 232)

    def _canvas_size(self) -> Tuple[int, int]:
        return max(60, self.canvas.winfo_width()), max(60, self.canvas.winfo_height())

    def _on_canvas_resize(self, _event):
        if self._resize_job:
            self.after_cancel(self._resize_job)
        self._resize_job = self.after(40, self._after_resize)

    def _after_resize(self):
        self._resize_job = None
        self.render()

    def _schedule_render(self, delay=16):
        """Coalesce rapid pan/zoom events into at most one render per frame."""
        if self._render_job is None:
            self._render_job = self.after(delay, self._run_scheduled_render)

    def _run_scheduled_render(self):
        self._render_job = None
        self.render()

    def _schedule_paint(self, delay=16):
        """Coalesce crop-handle motion events without rebuilding the base preview."""
        if self._paint_job is None:
            self._paint_job = self.after(delay, self._run_scheduled_paint)

    def _run_scheduled_paint(self):
        self._paint_job = None
        self._paint()

    def _checker(self, w: int, h: int) -> Image.Image:
        dark = mode_is_dark()
        key = (w, h, dark)
        if self._checker_key != key:
            c1, c2 = ((58, 63, 74), (46, 50, 60)) if dark else ((255, 255, 255), (222, 226, 233))
            s = 10
            tile = Image.new("RGB", (s * 2, s * 2), c1)
            tile.paste(c2, (s, 0, s * 2, s))
            tile.paste(c2, (0, s, s, s * 2))
            row = Image.new("RGB", (w, s * 2))
            for x in range(0, w, s * 2):
                row.paste(tile, (x, 0))
            full = Image.new("RGB", (w, h))
            for y in range(0, h, s * 2):
                full.paste(row, (0, y))
            self._checker_img, self._checker_key = full, key
        return self._checker_img  # type: ignore[return-value]

    def _compose_base(self, img: Image.Image, cw: int, ch: int) -> Image.Image:
        z = self.zoom
        canvas_img = Image.new("RGB", (cw, ch), self._canvas_bg_rgb())
        iw, ih = img.size
        x0 = max(0, int(math.floor(-self.ox / z)))
        y0 = max(0, int(math.floor(-self.oy / z)))
        x1 = min(iw, int(math.ceil((cw - self.ox) / z)))
        y1 = min(ih, int(math.ceil((ch - self.oy) / z)))
        if x1 <= x0 or y1 <= y0:
            return canvas_img
        region = img.crop((x0, y0, x1, y1))
        dw = max(1, int(round((x1 - x0) * z)))
        dh = max(1, int(round((y1 - y0) * z)))
        if (dw, dh) != region.size:
            if z >= 3:
                region = region.resize((dw, dh), RS.NEAREST)
            else:
                try:
                    region = region.resize((dw, dh), RS.BILINEAR, reducing_gap=2.0)
                except TypeError:  # very old Pillow
                    region = region.resize((dw, dh), RS.BILINEAR)
        dx = int(round(self.ox + x0 * z))
        dy = int(round(self.oy + y0 * z))
        if region.mode == "RGBA":
            tile = self._checker(cw, ch).crop((dx, dy, dx + dw, dy + dh))
            tile.paste(region, (0, 0), region)
            canvas_img.paste(tile, (dx, dy))
        else:
            canvas_img.paste(region, (dx, dy))
        return canvas_img

    def render(self):
        c = self.canvas
        it = self.current
        c.delete("sel", "empty", "loading")
        if not it:
            self._base = None
            self._base_photo = None
            self._dark = None
            self._cache_key = None
            if self._canvas_image_id is not None:
                c.delete(self._canvas_image_id)
                self._canvas_image_id = None
            self._draw_empty()
            self._update_zoom_label()
            return
        if not it.history:
            self._base = None
            self._base_photo = None
            self._dark = None
            self._cache_key = None
            if self._canvas_image_id is not None:
                c.delete(self._canvas_image_id)
                self._canvas_image_id = None
            self._draw_loading()
            self._update_zoom_label()
            return
        cw, ch = self._canvas_size()
        key = (id(it), it.rev, cw, ch, round(self.zoom, 5), round(self.ox, 1), round(self.oy, 1),
               mode_is_dark())
        if key != self._cache_key:
            self._base = self._compose_base(it.image, cw, ch)
            self._base_photo = None
            self._dark = None
            self._cache_key = key
        self._paint()
        self._update_zoom_label()

    def _paint(self):
        """Paint cached pixels; crop motion is frame-coalesced by _schedule_paint."""
        c = self.canvas
        c.delete("sel")
        if self._base is None:
            return
        frame = self._base
        box = self._sel_screen_box()
        if self.crop_active and box:
            if self._dark is None:
                self._dark = Image.blend(
                    self._base, Image.new("RGB", self._base.size, (0, 0, 0)), 0.62)
            bw, bh = self._base.size
            x0, y0, x1, y1 = [int(round(v)) for v in box]
            cx0, cy0, cx1, cy1 = max(0, x0), max(0, y0), min(bw, x1), min(bh, y1)
            frame = self._dark.copy()
            if cx1 > cx0 and cy1 > cy0:
                frame.paste(self._base.crop((cx0, cy0, cx1, cy1)), (cx0, cy0))
        if frame is self._base:
            if self._base_photo is None:
                self._base_photo = ImageTk.PhotoImage(self._base)
            self._photo = self._base_photo
        else:
            self._photo = ImageTk.PhotoImage(frame)
        if self._canvas_image_id is None:
            self._canvas_image_id = c.create_image(
                0, 0, anchor="nw", image=self._photo, tags="bg")
        else:
            c.itemconfigure(self._canvas_image_id, image=self._photo)
        if self.crop_active and box:
            self._draw_selection(box)

    def _draw_loading(self):
        cw, ch = self._canvas_size()
        self.canvas.create_text(cw / 2, ch / 2, text="Loading image...",
                                fill="#8B94A3", font=(FONT_FAMILY, 14), tags="loading")

    def _draw_empty(self):
        cw, ch = self._canvas_size()
        fg = "#8B94A3"
        self.canvas.create_text(cw / 2, ch / 2 - 14, text="Import PNG images to start editing",
                                fill="#C8CED9" if mode_is_dark() else "#2A3140",
                                font=(FONT_FAMILY, 17, "bold"), tags="empty")
        self.canvas.create_text(cw / 2, ch / 2 + 16, text="Click here or press Ctrl+O", fill=fg,
                                font=(FONT_FAMILY, 12), tags="empty")

    def _draw_selection(self, box):
        c = self.canvas
        x0, y0, x1, y1 = box
        c.create_rectangle(x0, y0, x1, y1, outline=CROP_LINE, width=2, tags="sel")
        for i in (1, 2):
            xx = x0 + (x1 - x0) * i / 3
            yy = y0 + (y1 - y0) * i / 3
            c.create_line(xx, y0, xx, y1, fill="#FFFFFF", dash=(2, 5), tags="sel")
            c.create_line(x0, yy, x1, yy, fill="#FFFFFF", dash=(2, 5), tags="sel")
        for hx, hy in self._handle_points(box).values():
            c.create_rectangle(hx - 5, hy - 5, hx + 5, hy + 5, fill="#FFFFFF", outline=CROP_LINE,
                               width=2, tags="sel")
        w = int(round(self.sel[2] - self.sel[0]))
        h = int(round(self.sel[3] - self.sel[1]))
        ty = y0 - 16 if y0 > 30 else y1 + 16
        txt = c.create_text((x0 + x1) / 2, ty, text=f"{w} \u00D7 {h}", fill="#FFFFFF",
                            font=(FONT_FAMILY, 10, "bold"), tags="sel")
        bx = c.bbox(txt)
        if bx:
            pill = c.create_rectangle(bx[0] - 7, bx[1] - 3, bx[2] + 7, bx[3] + 3, fill="#0B0E12",
                                      outline="", tags="sel")
            c.tag_lower(pill, txt)

    def _update_zoom_label(self):
        self.lbl_zoom.configure(text=f"{round(self.zoom * 100)}%")

    # ---- coordinate helpers ------------------------------------------ #
    def _to_img(self, sx: float, sy: float) -> Tuple[float, float]:
        return (sx - self.ox) / self.zoom, (sy - self.oy) / self.zoom

    def _sel_screen_box(self):
        if not self.sel:
            return None
        x0, y0, x1, y1 = self.sel
        z = self.zoom
        return x0 * z + self.ox, y0 * z + self.oy, x1 * z + self.ox, y1 * z + self.oy

    @staticmethod
    def _handle_points(box):
        x0, y0, x1, y1 = box
        xm, ym = (x0 + x1) / 2, (y0 + y1) / 2
        return {"nw": (x0, y0), "ne": (x1, y0), "se": (x1, y1), "sw": (x0, y1),
                "n": (xm, y0), "s": (xm, y1), "e": (x1, ym), "w": (x0, ym)}

    # ---- view control ------------------------------------------------ #
    def fit_view(self):
        it = self.current
        if not it:
            self.render()
            return
        cw, ch = self._canvas_size()
        iw, ih = it.size
        z = min((cw - 48) / iw, (ch - 48) / ih)
        self.zoom = clamp(z, MIN_ZOOM, 4.0)
        self.ox = (cw - iw * self.zoom) / 2
        self.oy = (ch - ih * self.zoom) / 2
        self.render()

    def zoom_actual(self):
        if not self.current:
            return
        cw, ch = self._canvas_size()
        self._zoom_at(cw / 2, ch / 2, 1.0 / self.zoom)

    def _zoom_center(self, factor: float):
        cw, ch = self._canvas_size()
        self._zoom_at(cw / 2, ch / 2, factor)

    def _zoom_at(self, sx: float, sy: float, factor: float):
        if not self.current:
            return
        ix, iy = self._to_img(sx, sy)
        nz = clamp(self.zoom * factor, MIN_ZOOM, MAX_ZOOM)
        self.ox = sx - ix * nz
        self.oy = sy - iy * nz
        self.zoom = nz
        self._clamp_pan()
        self._schedule_render()

    def _clamp_pan(self):
        it = self.current
        if not it:
            return
        cw, ch = self._canvas_size()
        iw, ih = it.size
        keep = 60
        self.ox = clamp(self.ox, keep - iw * self.zoom, cw - keep)
        self.oy = clamp(self.oy, keep - ih * self.zoom, ch - keep)

    def _on_wheel(self, e):
        self._zoom_at(e.x, e.y, 1.12 if e.delta > 0 else 1 / 1.12)

    def _on_tab_change(self):
        self.crop_active = self.tabs.get() == "Crop"
        self._set_cursor("arrow")
        self.render()

    def _set_cursor(self, name: str):
        if name == self._cursor:
            return
        try:
            self.canvas.configure(cursor=name)
            self._cursor = name
        except tk.TclError:
            self.canvas.configure(cursor="arrow")
            self._cursor = "arrow"

    # ================================================================== #
    #  Mouse interaction (crop box, pan)
    # ================================================================== #
    def _start_pan(self, e):
        if not self.current:
            return
        self._drag = {"mode": "pan", "x": e.x, "y": e.y, "ox": self.ox, "oy": self.oy}
        self._set_cursor("fleur")

    def _hit_test(self, sx, sy) -> Optional[str]:
        box = self._sel_screen_box()
        if not box:
            return None
        pts = self._handle_points(box)
        for name in HANDLE_NAMES:
            hx, hy = pts[name]
            if abs(sx - hx) <= HANDLE_HIT and abs(sy - hy) <= HANDLE_HIT:
                return name
        x0, y0, x1, y1 = box
        if x0 <= sx <= x1 and y0 <= sy <= y1:
            return "move"
        return None

    def _on_press(self, e):
        if not self.current:
            self.import_images()
            return
        self.canvas.focus_set()
        if not self.crop_active:
            self._start_pan(e)
            return
        ix, iy = self._to_img(e.x, e.y)
        hit = self._hit_test(e.x, e.y)
        if hit:
            self._drag = {"mode": hit, "start": (ix, iy), "rect": list(self.sel)}
        else:
            w, h = self.current.size
            self.sel = None
            self._drag = {"mode": "new", "anchor": (clamp(ix, 0, w), clamp(iy, 0, h))}
            self._sync_crop_entries()

    def _on_drag(self, e):
        d = self._drag
        if not d or not self.current:
            return
        if d["mode"] == "pan":
            self.ox = d["ox"] + (e.x - d["x"])
            self.oy = d["oy"] + (e.y - d["y"])
            self._clamp_pan()
            self._schedule_render()
            return
        W, H = self.current.size
        ix, iy = self._to_img(e.x, e.y)
        ratio = self._current_ratio()
        mode = d["mode"]
        if mode == "new":
            ax, ay = d["anchor"]
            self.sel = self._corner_rect(ax, ay, ix, iy, ratio, W, H)
        elif mode == "move":
            x0, y0, x1, y1 = d["rect"]
            w, h = x1 - x0, y1 - y0
            nx = clamp(x0 + ix - d["start"][0], 0, W - w)
            ny = clamp(y0 + iy - d["start"][1], 0, H - h)
            self.sel = [nx, ny, nx + w, ny + h]
        else:
            self.sel = self._resize_rect(d["rect"], mode, ix, iy, ratio, W, H)
        self._sync_crop_entries(update_buttons=False)
        self._schedule_paint()

    def _on_release(self, _e):
        d, self._drag = self._drag, None
        if not d:
            return
        if d["mode"] == "pan":
            self._set_cursor("arrow" if self.crop_active else "hand2")
            return
        if self.sel:
            x0, y0, x1, y1 = [int(round(v)) for v in self.sel]
            if x1 - x0 < 2 or y1 - y0 < 2:
                self.sel = None
            else:
                self.sel = [float(x0), float(y0), float(x1), float(y1)]
        self._sync_crop_entries()
        if self._paint_job is not None:
            try:
                self.after_cancel(self._paint_job)
            except tk.TclError:
                pass
            self._paint_job = None
        self._paint()

    def _on_motion(self, e):
        if self.current:
            ix, iy = self._to_img(e.x, e.y)
            w, h = self.current.size
            if 0 <= ix < w and 0 <= iy < h:
                coord_text = f"x {int(ix)}   y {int(iy)}"
            else:
                coord_text = ""
            if coord_text != self._last_coord_text:
                self._last_coord_text = coord_text
                self.lbl_coords.configure(text=coord_text)
        if self._drag:
            return
        if not self.current:
            self._set_cursor("hand2")
        elif self.crop_active:
            self._set_cursor(cursor_for(self._hit_test(e.x, e.y) or "new"))
        else:
            self._set_cursor("hand2")

    # ---- crop geometry ------------------------------------------------ #
    @staticmethod
    def _corner_rect(ax, ay, px, py, ratio, W, H):
        """Rectangle between a fixed corner (ax, ay) and the pointer, optional ratio."""
        px, py = clamp(px, 0, W), clamp(py, 0, H)
        sx = 1 if px >= ax else -1
        sy = 1 if py >= ay else -1
        w, h = abs(px - ax), abs(py - ay)
        if ratio:
            if w > h * ratio:
                h = w / ratio
            else:
                w = h * ratio
            max_w = (W - ax) if sx > 0 else ax
            max_h = (H - ay) if sy > 0 else ay
            if w > max_w:
                w, h = max_w, max_w / ratio
            if h > max_h:
                w, h = max_h * ratio, max_h
        x0, x1 = (ax, ax + w) if sx > 0 else (ax - w, ax)
        y0, y1 = (ay, ay + h) if sy > 0 else (ay - h, ay)
        return [x0, y0, x1, y1]

    def _resize_rect(self, rect, handle, px, py, ratio, W, H):
        x0, y0, x1, y1 = rect
        px, py = clamp(px, 0, W), clamp(py, 0, H)
        if len(handle) == 2:                             # corner handle
            ax = x1 if "w" in handle else x0
            ay = y1 if "n" in handle else y0
            return self._corner_rect(ax, ay, px, py, ratio, W, H)
        low = 1.0
        if not ratio:                                    # free edge drag
            if handle == "w":
                x0 = min(px, x1 - low)
            elif handle == "e":
                x1 = max(px, x0 + low)
            elif handle == "n":
                y0 = min(py, y1 - low)
            else:
                y1 = max(py, y0 + low)
            return [x0, y0, x1, y1]
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2            # edge drag with fixed ratio
        if handle in ("w", "e"):
            fixed = x1 if handle == "w" else x0
            w = min(max(low, abs(px - fixed)), fixed if handle == "w" else W - fixed)
            h = w / ratio
            max_h = 2 * min(cy, H - cy)
            if h > max_h:
                h, w = max_h, max_h * ratio
            nx0, nx1 = (fixed - w, fixed) if handle == "w" else (fixed, fixed + w)
            return [nx0, cy - h / 2, nx1, cy + h / 2]
        fixed = y1 if handle == "n" else y0
        h = min(max(low, abs(py - fixed)), fixed if handle == "n" else H - fixed)
        w = h * ratio
        max_w = 2 * min(cx, W - cx)
        if w > max_w:
            w, h = max_w, max_w / ratio
        ny0, ny1 = (fixed - h, fixed) if handle == "n" else (fixed, fixed + h)
        return [cx - w / 2, ny0, cx + w / 2, ny1]

    def _current_ratio(self) -> Optional[float]:
        val = RATIOS.get(self.ratio_menu.get())
        if val is None or not self.current:
            return None
        if val == "orig":
            w, h = self.current.size
            return w / h
        return val[0] / val[1]

    # ================================================================== #
    #  Crop tab actions
    # ================================================================== #
    def _sync_crop_entries(self, update_buttons: bool = True):
        self._crop_busy = True
        if self.sel:
            x0, y0, x1, y1 = [int(round(v)) for v in self.sel]
            vals = {"x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0}
        else:
            vals = {k: "" for k in "xywh"}
        for k, v in vals.items():
            self.crop_vars[k].set(str(v))
        self._crop_busy = False
        self._update_selection_detail()
        if update_buttons:
            self._update_buttons()

    def _on_crop_entry(self, _event=None):
        if self._crop_busy or not self.current:
            return
        W, H = self.current.size
        defaults = {"x": 0, "y": 0, "w": W, "h": H}
        raw = {k: self.crop_vars[k].get().strip() for k in "xywh"}
        if not any(raw.values()):
            return
        try:
            v = {k: (int(raw[k]) if raw[k] else defaults[k]) for k in "xywh"}
        except ValueError:
            self._sync_crop_entries()
            return
        x = int(clamp(v["x"], 0, W - 1))
        y = int(clamp(v["y"], 0, H - 1))
        w = int(clamp(v["w"], 1, W - x))
        h = int(clamp(v["h"], 1, H - y))
        self.sel = [float(x), float(y), float(x + w), float(y + h)]
        self._sync_crop_entries()
        self._paint()

    def _on_ratio_change(self, _value=None):
        ratio = self._current_ratio()
        if ratio and self.sel and self.current:
            W, H = self.current.size
            x0, y0, x1, y1 = self.sel
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            w, h = x1 - x0, y1 - y0
            if w / h > ratio:
                w = h * ratio
            else:
                h = w / ratio
            w, h = min(w, W), min(h, H)
            nx = clamp(cx - w / 2, 0, W - w)
            ny = clamp(cy - h / 2, 0, H - h)
            self.sel = [nx, ny, nx + w, ny + h]
            self._sync_crop_entries()
            self._paint()

    def select_all_crop(self):
        if self.current:
            W, H = self.current.size
            self.sel = [0.0, 0.0, float(W), float(H)]
            self._sync_crop_entries()
            self._paint()

    def clear_selection(self):
        if self.sel:
            self.sel = None
            self._sync_crop_entries()
            self._paint()

    def apply_crop_if_active(self):
        if self.crop_active:
            self.apply_crop()

    def apply_crop(self):
        it = self.current
        if not it:
            return
        if not self.sel:
            self.set_status("Drag on the preview to select the area you want to keep.", "warn")
            return
        if not it.history:
            self.set_status("The image is still loading. Please wait.", "warn")
            return
        W, H = it.size
        x0, y0, x1, y1 = [int(round(v)) for v in self.sel]
        x0, y0 = int(clamp(x0, 0, W - 1)), int(clamp(y0, 0, H - 1))
        x1, y1 = int(clamp(x1, x0 + 1, W)), int(clamp(y1, y0 + 1, H))
        source = it.history[it.hidx]
        revision = it.rev

        def worker(_report):
            cropped = source.crop((x0, y0, x1, y1))
            return cropped, make_thumb(cropped)

        def success(result):
            cropped, thumb = result
            if it not in self.items or it.rev != revision:
                self.set_status("Crop result was discarded because the image changed meanwhile.", "warn")
                return
            it.push(cropped)
            self.sel = None
            self._after_edit(it, fit=True, thumb=thumb)
            self.set_status(
                f"Crop applied: {x1 - x0} × {y1 - y0} px. Use Save or Save a copy to keep it.", "ok")

        self._submit_background("Crop", worker, success, busy=True)

    # ================================================================== #
    #  Resize tab logic
    # ================================================================== #
    def _on_rs_mode(self, mode: str):
        if mode == "Pixels":
            self.pct_block.grid_remove()
            self.px_block.grid(row=1, column=0, columnspan=2, sticky="ew")
        else:
            self.px_block.grid_remove()
            self.pct_block.grid(row=1, column=0, columnspan=2, sticky="ew")
        self._rs_update_preview()

    def _on_pct(self, value):
        self.lbl_pct.configure(text=f"{int(round(float(value)))}%")
        self._rs_update_preview()

    @staticmethod
    def _to_int(var: tk.StringVar) -> Optional[int]:
        try:
            return int(float(var.get().strip()))
        except ValueError:
            return None

    def _on_rs_edit(self, which: str):
        if self._rs_busy:
            return
        self._rs_last = which
        self._rs_touched = True
        if self.rs_lock.get():
            self._rs_sync_from(which)
        self._rs_update_preview()

    def _on_lock_toggle(self):
        if self.rs_lock.get():
            self._rs_sync_from(self._rs_last)
        self._rs_update_preview()

    def _rs_sync_from(self, which: str):
        it = self.current
        if not it:
            return
        iw, ih = it.size
        v = self._to_int(self.rs_w if which == "w" else self.rs_h)
        if not v or v < 1:
            return
        self._rs_busy = True
        if which == "w":
            self.rs_h.set(str(max(1, round(v * ih / iw))))
        else:
            self.rs_w.set(str(max(1, round(v * iw / ih))))
        self._rs_busy = False

    def _rs_reset(self):
        self._rs_touched = False
        self._rs_on_image_change()

    def _rs_on_image_change(self):
        it = self.current
        if it and not self._rs_touched:
            self._rs_busy = True
            self.rs_w.set(str(it.size[0]))
            self.rs_h.set(str(it.size[1]))
            self._rs_busy = False
        elif it and self.rs_lock.get():
            self._rs_sync_from(self._rs_last)
        elif not it:
            self._rs_busy = True
            self.rs_w.set("")
            self.rs_h.set("")
            self._rs_busy = False
        self._rs_update_preview()

    def _target_size(self, size: Tuple[int, int]) -> Tuple[int, int]:
        iw, ih = size
        if self.rs_mode.get() == "Percent":
            p = self.rs_pct.get() / 100.0
            w, h = max(1, round(iw * p)), max(1, round(ih * p))
        else:
            tw, th = self._to_int(self.rs_w), self._to_int(self.rs_h)
            if self.rs_lock.get():
                if self._rs_last == "w":
                    if not tw or tw < 1:
                        raise ValueError("Enter a valid width in pixels.")
                    w, h = tw, max(1, round(tw * ih / iw))
                else:
                    if not th or th < 1:
                        raise ValueError("Enter a valid height in pixels.")
                    w, h = max(1, round(th * iw / ih)), th
            else:
                if not tw or not th or tw < 1 or th < 1:
                    raise ValueError("Enter a valid width and height in pixels.")
                w, h = tw, th
        if w > MAX_DIM or h > MAX_DIM:
            raise ValueError(f"The result ({w} \u00D7 {h}) is too large. Keep each side under {MAX_DIM} px.")
        return w, h

    def _rs_targets(self) -> List[ImageItem]:
        if self.rs_scope.get() == "This image":
            return [self.current] if self.current else []
        return [i for i in self.items if i.checked.get()]

    def _rs_update_preview(self):
        parts = []
        it = self.current
        if it:
            try:
                w, h = self._target_size(it.size)
                parts.append(f"This image becomes {w} \u00D7 {h} px.")
            except ValueError:
                pass
        if self.rs_scope.get() == "All checked":
            n = len(self._rs_targets())
            lock = self.rs_lock.get() and self.rs_mode.get() == "Pixels"
            parts.append(f"{n} checked image{'s' if n != 1 else ''} will be resized."
                         + (" Each keeps its own aspect ratio." if lock else ""))
        self.lbl_rs_info.configure(text="  ".join(parts))

    def apply_resize(self):
        targets = self._rs_targets()
        if not targets:
            self.set_status("Select an image, or tick some images, before resizing.", "warn")
            return
        plan = []
        try:
            for item in targets:
                plan.append((item, self._target_size(item.size)))
        except ValueError as exc:
            messagebox.showwarning("Check the size", str(exc))
            return

        filt = FILTERS[self.rs_filter.get()]
        # Snapshot immutable Pillow references on the GUI thread. Unloaded images
        # are decoded by the worker, never by the interface thread.
        work_items = []
        for item, (width, height) in plan:
            source = item.history[item.hidx] if item.history else None
            work_items.append((item, item.rev, item.path, source, item.size, width, height))

        def worker(report):
            results, errors = [], []
            total = len(work_items)
            for index, (item, revision, path, source, old_size, width, height) in enumerate(work_items, 1):
                try:
                    if (width, height) != old_size:
                        original = source if source is not None else load_png_pixels(path)
                        resized = original.resize((width, height), filt)
                        thumb = make_thumb(resized)
                        results.append((item, revision, original, resized, thumb))
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{item.name}: {exc}")
                report(index / total)
            return results, errors

        def success(result):
            results, errors = result
            changed = []
            skipped = 0
            for item, revision, original, resized, thumb in results:
                if item not in self.items or item.rev != revision:
                    skipped += 1
                    continue
                if not item.history:
                    item.history = [original]
                    item.hidx = 0
                    item.saved_idx = 0
                item.push(resized)
                self._refresh_row(item, rebuild_thumb=False, thumb=thumb)
                changed.append(item)

            if self.current in changed:
                self.sel = None
                self._sync_crop_entries()
                self._rs_on_image_change()
                self._refresh_all(fit=True)
            self._update_buttons()
            if errors:
                messagebox.showerror("Some images could not be resized", "\n".join(errors[:10]))
            if skipped:
                self.set_status(f"Resized {len(changed)}; skipped {skipped} changed image(s).", "warn")
            elif errors:
                self.set_status(f"Resized {len(changed)}, failed {len(errors)}.", "warn")
            else:
                self.set_status(
                    f"Resized {len(changed)} image{'s' if len(changed) != 1 else ''}. "
                    "Use Save or Export to write the files.", "ok")

        def failure(exc):
            self.set_status(f"Resize failed: {exc}", "error")
            messagebox.showerror("Resize failed", str(exc))

        self.set_status(f"Resizing {len(plan)} image(s)...", "info")
        self._submit_background("Resize", worker, success, failure, busy=True, progress=True)

    # ================================================================== #
    #  Undo / redo / revert
    # ================================================================== #
    def _after_edit(self, it: ImageItem, fit: bool = True,
                    thumb: Optional[Image.Image] = None):
        self._refresh_row(it, rebuild_thumb=(thumb is None), thumb=thumb)
        self._sync_crop_entries()
        self._rs_on_image_change()
        self._refresh_all(fit=fit)

    def undo(self):
        it = self.current
        if it and it.undo():
            self.sel = None
            self._after_edit(it)
            self.set_status("Undone.", "info")

    def redo(self):
        it = self.current
        if it and it.redo():
            self.sel = None
            self._after_edit(it)
            self.set_status("Redone.", "info")

    def revert(self):
        it = self.current
        if it and it.revert():
            self.sel = None
            self._after_edit(it)
            self.set_status("Reverted to the originally imported image (you can undo this).", "info")

    # ================================================================== #
    #  Saving / exporting
    # ================================================================== #
    def save_current(self):
        it = self.current
        if not it:
            return
        if not it.dirty:
            self.set_status("Nothing to save. This image has no unsaved changes.", "info")
            return
        if not messagebox.askyesno("Overwrite original?",
                                   f"This replaces the file on disk:\n\n{it.path}\n\n"
                                   "Use 'Save a copy' to keep the original. Continue?"):
            return
        image = it.history[it.hidx]
        path, dpi, revision, history_index = it.path, it.dpi, it.rev, it.hidx

        def worker(_report):
            save_png(image, path, dpi)
            return None

        def success(_result):
            if it in self.items and it.rev == revision and it.hidx == history_index:
                it.saved_idx = it.hidx
                it.meta_size = it.size
                self._refresh_row(it, rebuild_thumb=False)
                self._update_details()
                self._update_buttons()
            self.set_status(f"Saved {os.path.basename(path)}.", "ok")

        self._submit_background("Save", worker, success, busy=True, progress=True)

    def save_copy(self):
        it = self.current
        if not it:
            return
        stem = os.path.splitext(it.name)[0]
        dest = filedialog.asksaveasfilename(
            title="Save a copy", defaultextension=".png", filetypes=[("PNG image", "*.png")],
            initialdir=os.path.dirname(it.path), initialfile=f"{stem}_copy.png")
        if not dest:
            return
        if not dest.lower().endswith(".png"):
            dest += ".png"
        image = it.history[it.hidx] if it.history else None
        source_path, dpi = it.path, it.dpi

        def worker(_report):
            source = image if image is not None else load_png_pixels(source_path)
            save_png(source, dest, dpi)
            return None

        def success(_result):
            self.set_status(f"Saved a copy: {dest}", "ok")

        self._submit_background("Save a copy", worker, success, busy=True, progress=True)

    def save_checked(self):
        targets = [i for i in self.items if i.checked.get() and i.dirty]
        if not targets:
            self.set_status("None of the checked images have unsaved changes.", "info")
            return
        if not messagebox.askyesno(
                "Overwrite originals?",
                f"This replaces {len(targets)} file{'s' if len(targets) != 1 else ''} on disk "
                "with the edited version.\nUse 'Export checked' to keep the originals. Continue?"):
            return
        snapshots = [(it, it.path, it.history[it.hidx], it.dpi, it.rev, it.hidx) for it in targets]

        def worker(report):
            saved, errors = [], []
            for index, (item, path, image, dpi, revision, history_index) in enumerate(snapshots, 1):
                try:
                    save_png(image, path, dpi)
                    saved.append((item, revision, history_index))
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{item.name}: {exc}")
                report(index / len(snapshots))
            return saved, errors

        def success(result):
            saved, errors = result
            for item, revision, history_index in saved:
                if item in self.items and item.rev == revision and item.hidx == history_index:
                    item.saved_idx = item.hidx
                    item.meta_size = item.size
                    self._refresh_row(item, rebuild_thumb=False)
            self._update_details()
            self._update_buttons()
            if errors:
                messagebox.showerror("Some files were not saved", "\n".join(errors[:10]))
            self.set_status(f"Saved {len(saved)} file{'s' if len(saved) != 1 else ''}.",
                             "ok" if not errors else "warn")

        self._submit_background("Save checked", worker, success, busy=True, progress=True)

    def export_checked(self):
        targets = [i for i in self.items if i.checked.get()]
        if not targets:
            self.set_status("Tick the images you want to export first.", "warn")
            return
        folder = filedialog.askdirectory(title="Choose a folder for the exported copies",
                                         initialdir=os.path.dirname(targets[0].path))
        if not folder:
            return
        snapshots = [(it, it.path, it.history[it.hidx] if it.history else None,
                      it.dpi, it.name) for it in targets]

        def worker(report):
            exported, errors = [], []
            for index, (item, source_path, image, dpi, name) in enumerate(snapshots, 1):
                try:
                    source = image if image is not None else load_png_pixels(source_path)
                    dest = unique_path(os.path.join(folder, name))
                    save_png(source, dest, dpi)
                    exported.append(dest)
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{name}: {exc}")
                report(index / len(snapshots))
            return exported, errors

        def success(result):
            exported, errors = result
            if errors:
                messagebox.showerror("Some files were not exported", "\n".join(errors[:10]))
            self.set_status(f"Exported {len(exported)} cop{'ies' if len(exported) != 1 else 'y'} to {folder}",
                            "ok" if not errors else "warn")

        self._submit_background("Export checked", worker, success, busy=True, progress=True)

    # ================================================================== #
    #  Renaming
    # ================================================================== #
    def rename_current(self):
        it = self.current
        if not it:
            return
        stem = self.rn_var.get().strip()
        if stem.lower().endswith(".png"):
            stem = stem[:-4]
        problem = validate_stem(stem)
        if problem:
            messagebox.showwarning("Cannot rename", problem)
            return
        new_path = os.path.join(os.path.dirname(it.path), stem + ".png")
        if new_path == it.path:
            self.set_status("The name is unchanged.", "info")
            return
        if os.path.exists(new_path) and os.path.normcase(new_path) != os.path.normcase(it.path):
            messagebox.showwarning("Cannot rename", f"A file named '{stem}.png' already exists in that folder.")
            return
        try:
            os.rename(it.path, new_path)
        except OSError as exc:
            messagebox.showerror("Rename failed", str(exc))
            return
        it.path = new_path
        self._refresh_row(it, rebuild_thumb=False)
        self._update_details()
        self.set_status(f"Renamed to {stem}.png", "ok")

    def _batch_plan(self) -> Tuple[List[Tuple[ImageItem, str]], Optional[str]]:
        targets = [i for i in self.items if i.checked.get()]
        base = self.br_base.get().strip()
        problem = validate_stem(base)
        if problem:
            return [], problem
        try:
            start = int(self.br_start.get().strip())
            if start < 0:
                raise ValueError
        except ValueError:
            return [], "Start number must be a whole number (0 or more)."
        pad = max(2, len(str(start + max(len(targets) - 1, 0))))
        plan = [(it, os.path.join(os.path.dirname(it.path), f"{base}_{start + k:0{pad}d}.png"))
                for k, it in enumerate(targets)]
        return plan, None

    def _update_batch_preview(self):
        if not hasattr(self, "lbl_br_preview"):
            return
        plan, problem = self._batch_plan()
        if problem:
            self.lbl_br_preview.configure(text=problem)
        elif not plan:
            self.lbl_br_preview.configure(text="Tick some images to rename them together.")
        else:
            first = os.path.basename(plan[0][1])
            last = os.path.basename(plan[-1][1])
            text = f"Result: {first}" + (f"  \u2026  {last}" if len(plan) > 1 else "")
            self.lbl_br_preview.configure(text=text)

    def batch_rename(self):
        plan, problem = self._batch_plan()
        if problem:
            messagebox.showwarning("Cannot rename", problem)
            return
        if not plan:
            self.set_status("Tick the images you want to rename first.", "warn")
            return
        norm = os.path.normcase
        moving = {norm(it.path) for it, _ in plan}
        for _, new in plan:
            if os.path.exists(new) and norm(new) not in moving:
                messagebox.showwarning("Cannot rename", f"'{os.path.basename(new)}' already exists in that folder.")
                return
        if not messagebox.askyesno("Rename files", f"Rename {len(plan)} file{'s' if len(plan) != 1 else ''} on disk?"):
            return
        staged: List[Tuple[ImageItem, str, str]] = []
        try:
            for k, (it, new) in enumerate(plan):          # step 1: move out of the way
                if it.path == new:
                    continue
                tmp = f"{it.path}.rename{k}.tmp"
                os.rename(it.path, tmp)
                staged.append((it, tmp, new))
            for it, tmp, new in staged:                   # step 2: final names
                os.rename(tmp, new)
                it.path = new
        except OSError as exc:
            for it, tmp, _ in staged:                     # best-effort rollback
                if os.path.exists(tmp):
                    try:
                        os.rename(tmp, it.path)
                    except OSError:
                        pass
            messagebox.showerror("Rename failed", str(exc))
        for it, _ in plan:
            self._refresh_row(it, rebuild_thumb=False)
        if self.current:
            self.rn_var.set(os.path.splitext(self.current.name)[0])
        self._update_details()
        self.set_status(f"Renamed {len(staged)} file{'s' if len(staged) != 1 else ''}.", "ok")

    # ================================================================== #
    #  Theme & shutdown
    # ================================================================== #
    def _toggle_theme(self):
        dark = bool(self.theme_switch.get())
        ctk.set_appearance_mode("dark" if dark else "light")
        self.theme_switch.configure(text="Dark" if dark else "Light")
        self.after(60, self._after_theme)

    def _after_theme(self):
        self._apply_canvas_theme()
        self.render()

    def _on_close(self):
        if any(i.dirty for i in self.items):
            if not messagebox.askyesno("Unsaved changes",
                                       "Some images have edits that are not saved.\nQuit anyway?"):
                return
        self._closing = True
        if self._worker_poll_job is not None:
            try:
                self.after_cancel(self._worker_poll_job)
            except tk.TclError:
                pass
        for job_name in ("_resize_job", "_render_job", "_paint_job"):
            job = getattr(self, job_name, None)
            if job is not None:
                try:
                    self.after_cancel(job)
                except tk.TclError:
                    pass
        self._executor.shutdown(wait=False, cancel_futures=True)
        self.destroy()


# --------------------------------------------------------------------------- #
def main():
    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("blue")
    app = PNGStudio()
    if len(sys.argv) > 1:
        files = [p for p in sys.argv[1:] if os.path.isfile(p)]
        if files:
            app.after(250, lambda: app.add_files(files))
    app.mainloop()


if __name__ == "__main__":
    main()
