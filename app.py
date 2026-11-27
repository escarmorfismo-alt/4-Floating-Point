import io
import os
import sys
import json
import math
import time
import queue
import random
import ctypes
import threading
from ctypes import wintypes
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from PIL import Image, ImageDraw, ImageTk

try:
    from chaos_engine import (
        encrypt_image,
        decrypt_to_ram,
        get_engine_name,
        is_gpu_active,
        set_force_cpu,
    )
except ImportError:
    from motor_caos import (
        encrypt_image,
        decrypt_to_ram,
        get_engine_name,
        is_gpu_active,
        set_force_cpu,
    )

APP_TITLE = "4-Floating-Point Program"
CARD_GAP = 16
CONFIG_FILENAME = "config.json"

# Neutral Dark Palette
BG_ROOT = "#0f0f0f"
BG_BAR = "#161616"
BG_SURFACE = "#1c1c1c"
BG_BTN = "#262626"
BG_BTN_HOVER = "#343434"
BG_INPUT = "#121212"
BORDER_SUBTLE = "#2b2b2b"
BORDER_ACTIVE = "#a3a3a3"
FG_PRIMARY = "#ececec"
FG_SECONDARY = "#9a9a9a"
FG_MUTED = "#6e6e6e"
FG_ERROR = "#ef4444"
FG_ERROR_SOFT = "#fca5a5"
BG_DANGER = "#991b1b"
BG_DANGER_HOVER = "#dc2626"
BG_DANGER_BAR = "#2a1215"
FG_OK = "#22c55e"
BG_BADGE = "#202020"

BG_CLEAR_BTN = "#451518"
BG_CLEAR_HOVER = "#691f24"
FG_CLEAR_TEXT = "#fecaca"

BG_RELOAD_BTN = "#3d3010"
BG_RELOAD_HOVER = "#594617"
FG_RELOAD_TEXT = "#fde047"

GALLERY_END_MESSAGES = [
    "That's all. Nothing left to decode here.",
    "You reached the end. Move along.",
    "End of the line. No more noise.",
    "Ah, you've reached the end.",
    "You've seen it all, get out!",
]

NOISE_END_MESSAGES = [
    "I think you put in the wrong key...",
    "Did you enjoy seeing the noises?",
    "What are you looking for here?",
    "Do you have any problem using my computer?",
    "Get out.",
]


def get_app_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def enable_windows_dpi_awareness():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def copy_pil_image_to_clipboard_ram(pil_img: Image.Image):
    """
    Copy a PIL image directly from RAM to the Windows clipboard as CF_DIB,
    avoiding any temporary files on disk.
    """
    if sys.platform != "win32":
        raise RuntimeError("Direct RAM clipboard copy is implemented for Windows.")

    rgb_img = pil_img.convert("RGB")
    buf = io.BytesIO()
    rgb_img.save(buf, format="BMP")
    dib_bytes = buf.getvalue()[14:]  # Strip 14-byte BITMAPFILEHEADER
    buf.close()

    CF_DIB = 8
    GMEM_MOVEABLE = 0x0002

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)

    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.restype = wintypes.HGLOBAL

    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL

    h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(dib_bytes))
    if not h_mem:
        raise MemoryError("Failed to allocate clipboard memory.")

    ptr = kernel32.GlobalLock(h_mem)
    if not ptr:
        kernel32.GlobalFree(h_mem)
        raise MemoryError("Failed to lock clipboard memory.")

    ctypes.memmove(ptr, dib_bytes, len(dib_bytes))
    kernel32.GlobalUnlock(h_mem)

    opened = False
    for _ in range(5):
        if user32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.02)

    if not opened:
        kernel32.GlobalFree(h_mem)
        raise RuntimeError("Could not open Windows clipboard.")

    try:
        user32.EmptyClipboard()
        res = user32.SetClipboardData(CF_DIB, h_mem)
        if not res:
            kernel32.GlobalFree(h_mem)
            raise RuntimeError("SetClipboardData failed.")
    finally:
        user32.CloseClipboard()


class IconSet:
    """
    Clean monochrome icons rendered via 4x supersampled vector geometry,
    or loaded from <app_dir>/icons/<name>.png if provided by the user.
    """
    def __init__(self, app_dir: str):
        self.app_dir = app_dir
        self.cache = {}

    def get(self, name: str, size: int = 16, color: str = FG_PRIMARY) -> ImageTk.PhotoImage:
        key = (name, size, color)
        if key in self.cache:
            return self.cache[key]

        custom_path = os.path.join(self.app_dir, "icons", f"{name}.png")
        if os.path.isfile(custom_path):
            with Image.open(custom_path) as im:
                im_rgba = im.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
                tk_im = ImageTk.PhotoImage(im_rgba)
                self.cache[key] = tk_im
                return tk_im

        s = size * 4
        img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        w = max(4, int(s * 0.09))
        p = int(s * 0.16)
        q = s - p
        mid = s // 2

        if name == "gallery":
            gap = int(s * 0.08)
            box = (q - p - gap) // 2
            for r in range(2):
                for c in range(2):
                    x0 = p + c * (box + gap)
                    y0 = p + r * (box + gap)
                    d.rectangle([x0, y0, x0 + box, y0 + box], outline=color, width=w)
        elif name == "encrypt":
            d.rounded_rectangle([p + s * 0.06, mid - s * 0.04, q - s * 0.06, q], radius=int(s * 0.08), outline=color, width=w)
            d.arc([p + s * 0.16, p, q - s * 0.16, mid + s * 0.14], start=180, end=360, fill=color, width=w)
        elif name == "settings":
            for i, y_frac in enumerate((0.28, 0.50, 0.72)):
                y = int(s * y_frac)
                d.line([p, y, q, y], fill=color, width=w)
                kx = int(s * (0.35 if i == 1 else 0.65))
                kr = int(s * 0.08)
                d.ellipse([kx - kr, y - kr, kx + kr, y + kr], fill=BG_BAR, outline=color, width=w)
        elif name == "folder":
            d.polygon(
                [
                    (p, p + s * 0.06),
                    (p + s * 0.28, p + s * 0.06),
                    (p + s * 0.36, p + s * 0.16),
                    (q, p + s * 0.16),
                    (q, q - s * 0.04),
                    (p, q - s * 0.04),
                ],
                outline=color,
                width=w,
            )
        elif name == "key":
            kr = int(s * 0.17)
            cx = p + kr + int(s * 0.04)
            d.ellipse([cx - kr, mid - kr, cx + kr, mid + kr], outline=color, width=w)
            d.line([cx + kr, mid, q, mid], fill=color, width=w)
            d.line([q - int(s * 0.08), mid, q - int(s * 0.08), mid + int(s * 0.14)], fill=color, width=w)
            d.line([q - int(s * 0.22), mid, q - int(s * 0.22), mid + int(s * 0.10)], fill=color, width=w)
        elif name == "refresh":
            d.arc([p, p, q, q], start=35, end=315, fill=color, width=w)
            ax, ay = q - int(s * 0.12), p + int(s * 0.20)
            d.polygon([(ax, ay), (ax - int(s * 0.18), ay + int(s * 0.02)), (ax - int(s * 0.03), ay - int(s * 0.15))], fill=color)
        elif name == "lock":
            d.line([mid, p, mid, mid], fill=color, width=w)
            d.arc([p + s * 0.04, p + s * 0.08, q - s * 0.04, q], start=300, end=240, fill=color, width=w)
        elif name == "back":
            d.line([p + s * 0.08, mid, q, mid], fill=color, width=w)
            d.line([p + s * 0.28, p + s * 0.20, p + s * 0.06, mid, p + s * 0.28, q - s * 0.20], fill=color, width=w, joint="curve")
        elif name == "prev":
            d.line([q - s * 0.16, p + s * 0.08, p + s * 0.16, mid, q - s * 0.16, q - s * 0.08], fill=color, width=w, joint="curve")
        elif name == "next":
            d.line([p + s * 0.16, p + s * 0.08, q - s * 0.16, mid, p + s * 0.16, q - s * 0.08], fill=color, width=w, joint="curve")
        elif name == "zoom_in":
            d.line([mid, p + s * 0.06, mid, q - s * 0.06], fill=color, width=w)
            d.line([p + s * 0.06, mid, q - s * 0.06, mid], fill=color, width=w)
        elif name == "zoom_out":
            d.line([p + s * 0.06, mid, q - s * 0.06, mid], fill=color, width=w)
        elif name == "fit":
            ln = int(s * 0.20)
            d.line([p, p + ln, p, p, p + ln, p], fill=color, width=w)
            d.line([q - ln, p, q, p, q, p + ln], fill=color, width=w)
            d.line([p, q - ln, p, q, p + ln, q], fill=color, width=w)
            d.line([q - ln, q, q, q, q, q - ln], fill=color, width=w)
        elif name == "copy":
            off = int(s * 0.16)
            d.rectangle([p + off, p, q, q - off], outline=color, width=w)
            d.rectangle([p, p + off, q - off, q], fill=BG_BAR, outline=color, width=w)
        elif name == "add":
            d.line([mid, p + s * 0.06, mid, q - s * 0.06], fill=color, width=w)
            d.line([p + s * 0.06, mid, q - s * 0.06, mid], fill=color, width=w)
        elif name == "clear":
            d.line([p + s * 0.08, p + s * 0.08, q - s * 0.08, q - s * 0.08], fill=color, width=w)
            d.line([q - s * 0.08, p + s * 0.08, p + s * 0.08, q - s * 0.08], fill=color, width=w)
        elif name == "eye":
            d.arc([p, p + s * 0.16, q, q - s * 0.16], start=190, end=350, fill=color, width=w)
            d.arc([p, p + s * 0.16, q, q - s * 0.16], start=10, end=170, fill=color, width=w)
            er = int(s * 0.11)
            d.ellipse([mid - er, mid - er, mid + er, mid + er], outline=color, width=w)
        elif name == "eye_off":
            d.arc([p, p + s * 0.16, q, q - s * 0.16], start=190, end=350, fill=color, width=w)
            d.arc([p, p + s * 0.16, q, q - s * 0.16], start=10, end=170, fill=color, width=w)
            er = int(s * 0.10)
            d.ellipse([mid - er, mid - er, mid + er, mid + er], outline=color, width=w)
            d.line([p + s * 0.04, q - s * 0.08, q - s * 0.04, p + s * 0.08], fill=color, width=w)
        elif name == "arrow_up":
            d.line([p + s * 0.12, mid + s * 0.10, mid, p + s * 0.14, q - s * 0.12, mid + s * 0.10], fill=color, width=w, joint="curve")
        elif name == "arrow_down":
            d.line([p + s * 0.12, mid - s * 0.10, mid, q - s * 0.14, q - s * 0.12, mid - s * 0.10], fill=color, width=w, joint="curve")
        elif name == "search":
            r = int(s * 0.24)
            cx = p + r + int(s * 0.02)
            cy = p + r + int(s * 0.02)
            d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=color, width=w)
            d.line([cx + int(r * 0.7), cy + int(r * 0.7), q - s * 0.04, q - s * 0.04], fill=color, width=w)
        elif name == "sort":
            d.line([p, p + s * 0.12, q, p + s * 0.12], fill=color, width=w)
            d.line([p + s * 0.12, mid, q - s * 0.12, mid], fill=color, width=w)
            d.line([p + s * 0.24, q - s * 0.12, q - s * 0.24, q - s * 0.12], fill=color, width=w)

        img_small = img.resize((size, size), Image.Resampling.LANCZOS)
        tk_im = ImageTk.PhotoImage(img_small)
        self.cache[key] = tk_im
        return tk_im


class ConfigManager:
    def __init__(self, app_dir: str):
        self.path = os.path.join(app_dir, CONFIG_FILENAME)
        user_home = os.path.expanduser("~")
        default_threads = min(6, os.cpu_count() or 4)
        self.defaults = {
            "vault_folder": os.path.join(user_home, "Pictures", "DataFolder"),
            "source_folder": os.path.join(user_home, "Downloads"),
            "show_filename": True,
            "show_resolution": True,
            "card_width": 280,
            "footer_font_size": 10,
            "images_per_page": 36,
            "preload_pages": 1,
            "max_threads": default_threads,
            "force_cpu": False,
            "ask_key_on_startup": True,
            "hide_console_5s": False,
            "auto_lock_minutes": 0,
            "gallery_sort": "Name (A-Z)",
            "window_geometry": "1260x800",
        }
        self.data = dict(self.defaults)
        self.load()

    def load(self):
        if os.path.isfile(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    for k, default_val in self.defaults.items():
                        if k in loaded and isinstance(loaded[k], type(default_val)):
                            self.data[k] = loaded[k]
            except Exception:
                pass
        self.data["card_width"] = max(200, min(420, int(self.data["card_width"])))
        self.data["footer_font_size"] = max(8, min(22, int(self.data["footer_font_size"])))
        self.data["images_per_page"] = max(6, min(120, int(self.data["images_per_page"])))
        self.data["preload_pages"] = max(0, min(5, int(self.data["preload_pages"])))
        self.data["max_threads"] = max(1, min(16, int(self.data["max_threads"])))
        self.data["auto_lock_minutes"] = max(0, min(120, int(self.data["auto_lock_minutes"])))

    def save(self):
        try:
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2)
        except Exception:
            pass


class KeyPromptDialog(tk.Toplevel):
    def __init__(self, parent, vault_folder: str, icons: IconSet):
        super().__init__(parent)
        self.result = ""
        self.showing = False
        self.icons = icons

        self.title(APP_TITLE)
        self.configure(bg=BG_SURFACE)
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        wrap = tk.Frame(self, bg=BG_SURFACE, padx=24, pady=20, highlightthickness=1, highlightbackground=BORDER_SUBTLE)
        wrap.pack(fill=tk.BOTH, expand=True)

        tk.Label(wrap, text="Enter Session Key", bg=BG_SURFACE, fg=FG_PRIMARY, font=("Segoe UI", 12, "bold")).pack(anchor="w")
        tk.Label(
            wrap,
            text=f"Vault folder: {vault_folder}\nKey is kept only in RAM and never stored on disk.",
            bg=BG_SURFACE,
            fg=FG_SECONDARY,
            font=("Segoe UI", 9),
            justify=tk.LEFT,
            wraplength=420,
        ).pack(anchor="w", pady=(4, 14))

        input_box = tk.Frame(wrap, bg=BG_INPUT, highlightthickness=1, highlightbackground=BORDER_SUBTLE)
        input_box.pack(fill=tk.X, pady=(0, 16))

        self.var_key = tk.StringVar()
        self.entry = tk.Entry(
            input_box,
            textvariable=self.var_key,
            show="*",
            bg=BG_INPUT,
            fg=FG_PRIMARY,
            insertbackground=FG_PRIMARY,
            relief=tk.FLAT,
            font=("Segoe UI", 10),
            width=36,
        )
        self.entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(10, 4), ipady=7)

        self.btn_eye = tk.Button(
            input_box,
            image=self.icons.get("eye", 16, FG_SECONDARY),
            bg=BG_INPUT,
            activebackground=BG_BTN_HOVER,
            relief=tk.FLAT,
            bd=0,
            padx=8,
            cursor="hand2",
            command=self._toggle_eye,
        )
        self.btn_eye.pack(side=tk.RIGHT, fill=tk.Y)

        btn_row = tk.Frame(wrap, bg=BG_SURFACE)
        btn_row.pack(fill=tk.X)

        tk.Button(
            btn_row,
            text="Unlock",
            bg=BG_BTN_HOVER,
            fg="#ffffff",
            activebackground="#474747",
            activeforeground="#ffffff",
            relief=tk.FLAT,
            padx=18,
            pady=6,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
            command=self._submit,
        ).pack(side=tk.RIGHT, padx=(8, 0))

        tk.Button(
            btn_row,
            text="Cancel",
            bg=BG_BTN,
            fg=FG_PRIMARY,
            activebackground=BG_BTN_HOVER,
            activeforeground="#ffffff",
            relief=tk.FLAT,
            padx=14,
            pady=6,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
            command=self._cancel,
        ).pack(side=tk.RIGHT)

        self.bind("<Return>", lambda e: self._submit())
        self.bind("<Escape>", lambda e: self._cancel())
        self.protocol("WM_DELETE_WINDOW", self._cancel)

        self.update_idletasks()
        px = parent.winfo_rootx() + max(0, (parent.winfo_width() - self.winfo_width()) // 2)
        py = parent.winfo_rooty() + max(0, (parent.winfo_height() - self.winfo_height()) // 2)
        self.geometry(f"+{px}+{py}")
        self.entry.focus_set()

    def _toggle_eye(self):
        self.showing = not self.showing
        self.entry.configure(show="" if self.showing else "*")
        icon_name = "eye_off" if self.showing else "eye"
        self.btn_eye.configure(image=self.icons.get(icon_name, 16, FG_PRIMARY if self.showing else FG_SECONDARY))

    def _submit(self):
        self.result = self.var_key.get()
        self.destroy()

    def _cancel(self):
        self.result = ""
        self.destroy()


class FourFloatingPointApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.app_dir = get_app_dir()
        self.config = ConfigManager(self.app_dir)
        set_force_cpu(self.config.data["force_cpu"])
        self.icons = IconSet(self.app_dir)

        self.root.title(APP_TITLE)
        self.root.configure(bg=BG_ROOT)
        self.root.geometry(self.config.data.get("window_geometry", "1260x800"))
        self.root.minsize(780, 520)

        self.session_key = ""
        self.active_tab = "gallery"
        self.shutting_down = False
        self.window_icon_tk = None
        self.window_icon_32_tk = None
        self.settings_dirty = False
        self._suspend_settings_trace = False

        # Gallery state (Pagination + Prefetch Cache + Search/Sort)
        self.all_files_meta = []
        self.filtered_files = []
        self.cards = []
        self.current_columns = 0
        self.session_id = 0
        self.page_job_id = 0
        self.current_page = 0
        self.total_pages = 1
        self.current_page_pending = 0
        self.preload_pending = []
        self.preload_inflight = 0
        self.allowed_cache_paths = set()
        self.thumb_cache = {}
        self.gallery_queue = queue.Queue()
        self.gallery_executor = ThreadPoolExecutor(max_workers=self.config.data["max_threads"])
        self.search_after_id = None
        self.current_normal_msg = random.choice(GALLERY_END_MESSAGES)
        self.current_noise_msg = random.choice(NOISE_END_MESSAGES)
        self.last_activity_ts = time.monotonic()

        # Focus state (Krita-style viewport + Undo/Redo)
        self.focus_mode = False
        self.focus_index = 0
        self.focus_pil = None
        self.focus_zoom = 1.0
        self.focus_fit_zoom = 1.0
        self.focus_pan_x = 0.0
        self.focus_pan_y = 0.0
        self.focus_tk_img = None
        self.focus_canvas_item_id = None
        self.focus_hq_after_id = None
        self.panning_active = False
        self.pan_start_x = 0
        self.pan_start_y = 0
        self.pan_orig_x = 0.0
        self.pan_orig_y = 0.0
        self.pan_start_state = None
        self.buf_base_pan_x = 0.0
        self.buf_base_pan_y = 0.0
        self.buf_dx0 = 0
        self.buf_dy0 = 0
        self.buf_dx1 = 0
        self.buf_dy1 = 0
        self.buf_ix0 = 0
        self.buf_iy0 = 0
        self.buf_ix1 = 0
        self.buf_iy1 = 0
        self.focus_undo_stack = []
        self.focus_redo_stack = []
        self.zoom_undo_after_id = None
        self.zoom_burst_start_state = None

        # Encrypt state
        self.encrypt_items = []
        self.encrypt_uid_counter = 0
        self.encrypt_queue = queue.Queue()
        self.encrypt_running = False
        self.encrypt_cancel_requested = False

        self._apply_window_icon()
        self._setup_ttk_styles()
        self._build_ui()
        self._bind_events()

        self.root.protocol("WM_DELETE_WINDOW", self.exit_and_clear)
        if self.config.data["hide_console_5s"]:
            self.root.after(5000, self._hide_console_window)
        self.root.after(80, self.startup_prompt)
        self.root.after(30, self._poll_queues)

    def _setup_ttk_styles(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "Neutral.Horizontal.TProgressbar",
            troughcolor=BG_INPUT,
            background=BORDER_ACTIVE,
            bordercolor=BORDER_SUBTLE,
            lightcolor=BORDER_ACTIVE,
            darkcolor=BORDER_ACTIVE,
            thickness=10,
        )

    def _make_btn(
        self,
        parent,
        text="",
        icon_name=None,
        command=None,
        padx=12,
        pady=6,
        bg=BG_BTN,
        hover_bg=BG_BTN_HOVER,
        fg=FG_PRIMARY,
        icon_color=None,
    ):
        ic = icon_color or fg
        kwargs = {
            "bg": bg,
            "fg": fg,
            "activebackground": hover_bg,
            "activeforeground": "#ffffff",
            "relief": tk.FLAT,
            "bd": 0,
            "padx": padx,
            "pady": pady,
            "font": ("Segoe UI", 9, "bold"),
            "cursor": "hand2",
            "command": command,
        }
        if icon_name:
            kwargs["image"] = self.icons.get(icon_name, 15, ic)
            kwargs["compound"] = tk.LEFT
            if text:
                kwargs["text"] = f"  {text}"
        else:
            kwargs["text"] = text
        btn = tk.Button(parent, **kwargs)
        btn.bind("<Enter>", lambda e, b=btn, h=hover_bg: b.configure(bg=h) if b["state"] != tk.DISABLED else None)
        btn.bind("<Leave>", lambda e, b=btn, base=bg: b.configure(bg=base) if b["state"] != tk.DISABLED else None)
        return btn

    def _create_key_input(self, parent, textvariable: tk.StringVar):
        box = tk.Frame(parent, bg=BG_INPUT, highlightthickness=1, highlightbackground=BORDER_SUBTLE)
        entry = tk.Entry(
            box,
            textvariable=textvariable,
            show="*",
            bg=BG_INPUT,
            fg=FG_PRIMARY,
            insertbackground=FG_PRIMARY,
            relief=tk.FLAT,
            font=("Segoe UI", 10),
        )
        entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(8, 4), ipady=6)

        state = {"visible": False}
        btn_eye = tk.Button(
            box,
            image=self.icons.get("eye", 15, FG_SECONDARY),
            bg=BG_INPUT,
            activebackground=BG_BTN_HOVER,
            relief=tk.FLAT,
            bd=0,
            padx=7,
            cursor="hand2",
        )

        def toggle():
            state["visible"] = not state["visible"]
            entry.configure(show="" if state["visible"] else "*")
            icon_n = "eye_off" if state["visible"] else "eye"
            col = FG_PRIMARY if state["visible"] else FG_SECONDARY
            btn_eye.configure(image=self.icons.get(icon_n, 15, col))

        btn_eye.configure(command=toggle)
        btn_eye.pack(side=tk.RIGHT, fill=tk.Y)
        return box, entry, btn_eye

    def _build_ui(self):
        self.top_bar = tk.Frame(self.root, bg=BG_BAR, pady=9, padx=14)
        self.top_bar.pack(fill=tk.X)

        tk.Label(
            self.top_bar,
            text=APP_TITLE,
            bg=BG_BAR,
            fg=FG_PRIMARY,
            font=("Segoe UI", 11, "bold"),
        ).pack(side=tk.LEFT, padx=(0, 16))

        tab_wrap = tk.Frame(self.top_bar, bg=BG_INPUT, padx=3, pady=3)
        tab_wrap.pack(side=tk.LEFT, padx=(0, 14))

        self.tab_buttons = {}
        for tab_id, label, icon in (
            ("gallery", "Gallery", "gallery"),
            ("encrypt", "Encrypt", "encrypt"),
            ("settings", "Settings", "settings"),
        ):
            btn = tk.Button(
                tab_wrap,
                text=f"  {label}",
                image=self.icons.get(icon, 14, FG_PRIMARY),
                compound=tk.LEFT,
                bg=BG_INPUT,
                fg=FG_SECONDARY,
                activebackground=BG_BTN_HOVER,
                activeforeground="#ffffff",
                relief=tk.FLAT,
                bd=0,
                padx=12,
                pady=5,
                font=("Segoe UI", 9, "bold"),
                cursor="hand2",
                command=lambda tid=tab_id: self.switch_tab(tid),
            )
            btn.pack(side=tk.LEFT, padx=2)
            self.tab_buttons[tab_id] = btn

        self.lbl_status = tk.Label(
            self.top_bar,
            text="Locked (no key in RAM)",
            bg=BG_BAR,
            fg=FG_SECONDARY,
            font=("Segoe UI", 9),
        )
        self.lbl_status.pack(side=tk.LEFT, padx=8)

        self._make_btn(
            self.top_bar,
            "Clear RAM",
            "lock",
            self.lock_vault,
            bg=BG_CLEAR_BTN,
            hover_bg=BG_CLEAR_HOVER,
            fg=FG_CLEAR_TEXT,
            icon_color=FG_CLEAR_TEXT,
        ).pack(side=tk.RIGHT, padx=4)
        self._make_btn(self.top_bar, "Key", "key", self.prompt_session_key).pack(side=tk.RIGHT, padx=4)
        self._make_btn(
            self.top_bar,
            "Reload",
            "refresh",
            self.reload_gallery,
            bg=BG_RELOAD_BTN,
            hover_bg=BG_RELOAD_HOVER,
            fg=FG_RELOAD_TEXT,
            icon_color=FG_RELOAD_TEXT,
        ).pack(side=tk.RIGHT, padx=4)
        self._make_btn(self.top_bar, "Folder", "folder", self.choose_vault_folder).pack(side=tk.RIGHT, padx=4)

        self.lbl_engine_badge = tk.Label(
            self.top_bar,
            text=get_engine_name(),
            bg=BG_BADGE,
            fg=FG_OK if is_gpu_active() else FG_SECONDARY,
            font=("Segoe UI", 8, "bold"),
            padx=10,
            pady=5,
            highlightthickness=1,
            highlightbackground=BORDER_SUBTLE,
        )
        self.lbl_engine_badge.pack(side=tk.RIGHT, padx=10)

        tk.Frame(self.root, bg=BORDER_SUBTLE, height=1).pack(fill=tk.X)

        self.workspace = tk.Frame(self.root, bg=BG_ROOT)
        self.workspace.pack(fill=tk.BOTH, expand=True)

        self._build_gallery_tab()
        self._build_focus_overlay()
        self._build_encrypt_tab()
        self._build_settings_tab()

        self.switch_tab("gallery")

    def _apply_window_icon(self):
        search_dirs = [self.app_dir, os.path.join(self.app_dir, "icons")]

        for base_dir in search_dirs:
            for fname in ("app_icon.ico", "icon.ico"):
                ico_path = os.path.join(base_dir, fname)
                if os.path.isfile(ico_path):
                    try:
                        self.root.iconbitmap(ico_path)
                        break
                    except Exception:
                        pass

        for base_dir in search_dirs:
            for fname in ("app_icon.png", "icon.png"):
                png_path = os.path.join(base_dir, fname)
                if os.path.isfile(png_path):
                    try:
                        with Image.open(png_path) as im:
                            im_rgba = im.convert("RGBA")
                            im_32 = im_rgba.resize((32, 32), Image.Resampling.LANCZOS)
                            self.window_icon_tk = ImageTk.PhotoImage(im_rgba)
                            self.window_icon_32_tk = ImageTk.PhotoImage(im_32)
                            self.root.iconphoto(True, self.window_icon_tk, self.window_icon_32_tk)
                            return
                    except Exception:
                        pass

        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle([4, 4, 60, 60], radius=12, fill="#1c1c1c", outline="#a3a3a3", width=3)
        d.rectangle([16, 16, 30, 30], outline="#ececec", width=3)
        d.rectangle([34, 16, 48, 30], outline="#737373", width=3)
        d.rectangle([16, 34, 30, 48], outline="#737373", width=3)
        d.rectangle([34, 34, 48, 48], fill="#ececec")
        self.window_icon_tk = ImageTk.PhotoImage(img)
        self.root.iconphoto(True, self.window_icon_tk)

    # -----------------------------------------------------------------
    # TAB 1: GALLERY
    # -----------------------------------------------------------------
    def _build_gallery_tab(self):
        self.frame_gallery = tk.Frame(self.workspace, bg=BG_ROOT)

        # Gallery Sub-toolbar: Search + Sort + Pagination
        sub_bar = tk.Frame(self.frame_gallery, bg=BG_BAR, padx=14, pady=8)
        sub_bar.pack(fill=tk.X)

        search_box = tk.Frame(sub_bar, bg=BG_INPUT, highlightthickness=1, highlightbackground=BORDER_SUBTLE)
        search_box.pack(side=tk.LEFT)

        tk.Label(
            search_box,
            image=self.icons.get("search", 14, FG_SECONDARY),
            bg=BG_INPUT,
            padx=8,
        ).pack(side=tk.LEFT)

        self.var_search_query = tk.StringVar()
        self.var_search_query.trace_add("write", lambda *args: self._on_search_changed())
        tk.Entry(
            search_box,
            textvariable=self.var_search_query,
            bg=BG_INPUT,
            fg=FG_PRIMARY,
            insertbackground=FG_PRIMARY,
            relief=tk.FLAT,
            font=("Segoe UI", 9),
            width=28,
        ).pack(side=tk.LEFT, ipady=4)

        tk.Button(
            search_box,
            image=self.icons.get("clear", 12, FG_SECONDARY),
            bg=BG_INPUT,
            activebackground=BG_BTN_HOVER,
            relief=tk.FLAT,
            bd=0,
            padx=7,
            cursor="hand2",
            command=lambda: self.var_search_query.set(""),
        ).pack(side=tk.RIGHT, fill=tk.Y)

        # Sort Order Menu Button (kept in Gallery tab)
        self.var_gallery_sort = tk.StringVar(value=self.config.data["gallery_sort"])
        self.btn_sort_menu = tk.Menubutton(
            sub_bar,
            text=f"  Sort: {self.var_gallery_sort.get()}",
            image=self.icons.get("sort", 14, FG_PRIMARY),
            compound=tk.LEFT,
            bg=BG_BTN,
            fg=FG_PRIMARY,
            activebackground=BG_BTN_HOVER,
            activeforeground="#ffffff",
            relief=tk.FLAT,
            padx=12,
            pady=5,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
        )
        self.btn_sort_menu.pack(side=tk.LEFT, padx=(12, 0))

        sort_menu = tk.Menu(
            self.btn_sort_menu,
            tearoff=0,
            bg=BG_SURFACE,
            fg=FG_PRIMARY,
            activebackground=BG_BTN_HOVER,
            activeforeground="#ffffff",
            font=("Segoe UI", 9),
        )
        for opt in (
            "Name (A-Z)",
            "Name (Z-A)",
            "Newest Modified",
            "Oldest Modified",
            "Largest Size",
            "Smallest Size",
        ):
            sort_menu.add_command(label=opt, command=lambda o=opt: self._set_gallery_sort(o))
        self.btn_sort_menu.configure(menu=sort_menu)

        # Pagination controls on right
        self.btn_next_page = self._make_btn(sub_bar, "Next", "next", lambda: self.change_gallery_page(1), padx=10, pady=4)
        self.btn_next_page.pack(side=tk.RIGHT, padx=(4, 0))

        self.lbl_page_info = tk.Label(
            sub_bar,
            text="Page 1 / 1",
            bg=BG_BAR,
            fg=FG_PRIMARY,
            font=("Segoe UI", 9, "bold"),
            padx=10,
        )
        self.lbl_page_info.pack(side=tk.RIGHT)

        self.btn_prev_page = self._make_btn(sub_bar, "Prev", "prev", lambda: self.change_gallery_page(-1), padx=10, pady=4)
        self.btn_prev_page.pack(side=tk.RIGHT, padx=(0, 4))

        tk.Frame(self.frame_gallery, bg=BORDER_SUBTLE, height=1).pack(fill=tk.X)

        self.gallery_canvas = tk.Canvas(self.frame_gallery, bg=BG_ROOT, highlightthickness=0)
        self.gallery_scroll = tk.Scrollbar(self.frame_gallery, orient=tk.VERTICAL, command=self.gallery_canvas.yview)
        self.gallery_canvas.configure(yscrollcommand=self.gallery_scroll.set)

        self.gallery_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.gallery_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.grid_inner = tk.Frame(self.gallery_canvas, bg=BG_ROOT)
        self.gallery_canvas_win = self.gallery_canvas.create_window((0, 0), window=self.grid_inner, anchor="nw")

        self.cards_frame = tk.Frame(self.grid_inner, bg=BG_ROOT)
        self.cards_frame.pack(fill=tk.X, anchor="nw")

        self.lbl_gallery_footer = tk.Label(
            self.grid_inner,
            text="",
            bg=BG_ROOT,
            fg=FG_MUTED,
            font=("Segoe UI", self.config.data["footer_font_size"]),
            pady=24,
        )

        self.grid_inner.bind(
            "<Configure>",
            lambda e: self.gallery_canvas.configure(scrollregion=self.gallery_canvas.bbox("all")),
        )
        self.gallery_canvas.bind("<Configure>", self._on_gallery_resize)

    # -----------------------------------------------------------------
    # FOCUS VIEWPORT (KRITA-STYLE PAN + ZOOM WITH SNAP + RAM CLIPBOARD)
    # -----------------------------------------------------------------
    def _build_focus_overlay(self):
        self.frame_focus = tk.Frame(self.root, bg="#0a0a0a")

        focus_bar = tk.Frame(self.frame_focus, bg=BG_BAR, pady=8, padx=14)
        focus_bar.pack(fill=tk.X)

        self._make_btn(focus_bar, "Back (ESC)", "back", self.exit_focus).pack(side=tk.LEFT)
        self._make_btn(focus_bar, "Prev", "prev", lambda: self.navigate_focus(-1)).pack(side=tk.LEFT, padx=(12, 4))
        self._make_btn(focus_bar, "Next", "next", lambda: self.navigate_focus(1)).pack(side=tk.LEFT, padx=4)

        tk.Frame(focus_bar, bg=BORDER_SUBTLE, width=1, height=22).pack(side=tk.LEFT, padx=10)

        self._make_btn(focus_bar, "", "zoom_out", lambda: self.step_zoom(1.0 / 1.25), padx=8).pack(side=tk.LEFT, padx=2)
        self.lbl_focus_zoom = tk.Label(
            focus_bar,
            text="100%",
            bg=BG_INPUT,
            fg=FG_PRIMARY,
            font=("Segoe UI", 9, "bold"),
            width=11,
            pady=5,
        )
        self.lbl_focus_zoom.pack(side=tk.LEFT, padx=4)
        self._make_btn(focus_bar, "", "zoom_in", lambda: self.step_zoom(1.25), padx=8).pack(side=tk.LEFT, padx=2)
        self._make_btn(focus_bar, "Fit", "fit", self.zoom_to_fit, padx=10).pack(side=tk.LEFT, padx=(6, 2))
        self._make_btn(focus_bar, "100%", None, self.zoom_to_100, padx=10).pack(side=tk.LEFT, padx=2)

        tk.Frame(focus_bar, bg=BORDER_SUBTLE, width=1, height=22).pack(side=tk.LEFT, padx=10)

        self._make_btn(focus_bar, "Copy Image", "copy", self.copy_focus_to_clipboard).pack(side=tk.LEFT, padx=2)

        self.lbl_focus_feedback = tk.Label(
            focus_bar, text="", bg=BG_BAR, fg=FG_OK, font=("Segoe UI", 9, "bold")
        )
        self.lbl_focus_feedback.pack(side=tk.RIGHT, padx=8)

        self.lbl_focus_title = tk.Label(
            focus_bar,
            text="",
            bg=BG_BAR,
            fg=FG_PRIMARY,
            font=("Segoe UI", 10, "bold"),
        )
        self.lbl_focus_title.pack(side=tk.LEFT, padx=14)

        tk.Frame(self.frame_focus, bg=BORDER_SUBTLE, height=1).pack(fill=tk.X)

        self.focus_canvas = tk.Canvas(self.frame_focus, bg="#0a0a0a", highlightthickness=0, cursor="crosshair")
        self.focus_canvas.pack(fill=tk.BOTH, expand=True)

        # Context Menu (Right-Click)
        self.focus_menu = tk.Menu(
            self.focus_canvas,
            tearoff=0,
            bg=BG_SURFACE,
            fg=FG_PRIMARY,
            activebackground=BG_BTN_HOVER,
            activeforeground="#ffffff",
            bd=1,
            font=("Segoe UI", 9),
        )
        self.focus_menu.add_command(label="Copy Image to Clipboard", command=self.copy_focus_to_clipboard)
        self.focus_menu.add_separator()
        self.focus_menu.add_command(label="Zoom to Fit", command=self.zoom_to_fit)
        self.focus_menu.add_command(label="Zoom to 100%", command=self.zoom_to_100)
        self.focus_menu.add_separator()
        self.focus_menu.add_command(label="Previous Image", command=lambda: self.navigate_focus(-1))
        self.focus_menu.add_command(label="Next Image", command=lambda: self.navigate_focus(1))
        self.focus_menu.add_separator()
        self.focus_menu.add_command(label="Back to Gallery", command=self.exit_focus)

        # Focus Canvas Events (Krita-style Middle-Click Pan + Wheel Zoom + Right-Click Menu)
        self.focus_canvas.bind("<Configure>", self._on_focus_canvas_resize)
        self.focus_canvas.bind("<ButtonPress-2>", self._on_pan_start)
        self.focus_canvas.bind("<B2-Motion>", self._on_pan_move)
        self.focus_canvas.bind("<ButtonRelease-2>", self._on_pan_end)
        self.focus_canvas.bind("<Double-Button-1>", self._on_focus_double_click)
        self.focus_canvas.bind("<Button-3>", self._on_focus_right_click)
        self.focus_canvas.bind("<Button-4>", lambda e: self.focus_undo())
        self.focus_canvas.bind("<Button-5>", lambda e: self.focus_redo())

    # -----------------------------------------------------------------
    # TAB 2: ENCRYPT (BATCH QUEUE)
    # -----------------------------------------------------------------
    def _build_encrypt_tab(self):
        self.frame_encrypt = tk.Frame(self.workspace, bg=BG_ROOT, padx=24, pady=20)

        header = tk.Frame(self.frame_encrypt, bg=BG_ROOT)
        header.pack(fill=tk.X, pady=(0, 14))

        tk.Label(
            header,
            text="Batch Image Encryption",
            bg=BG_ROOT,
            fg=FG_PRIMARY,
            font=("Segoe UI", 13, "bold"),
        ).pack(side=tk.LEFT)

        tk.Label(
            header,
            text="Images are transformed in RAM/GPU and saved directly as encrypted PNG files.",
            bg=BG_ROOT,
            fg=FG_SECONDARY,
            font=("Segoe UI", 9),
        ).pack(side=tk.LEFT, padx=16)

        paned = tk.PanedWindow(
            self.frame_encrypt,
            orient=tk.HORIZONTAL,
            bg=BORDER_SUBTLE,
            sashwidth=4,
            bd=0,
            relief=tk.FLAT,
        )
        paned.pack(fill=tk.BOTH, expand=True)

        left_panel = tk.Frame(paned, bg=BG_SURFACE, padx=18, pady=18)
        right_panel = tk.Frame(paned, bg=BG_SURFACE, padx=18, pady=18)
        paned.add(left_panel, minsize=320, width=370)
        paned.add(right_panel, minsize=460)

        tk.Label(
            left_panel, text="Destination Vault Folder", bg=BG_SURFACE, fg=FG_PRIMARY, font=("Segoe UI", 10, "bold")
        ).pack(anchor="w")

        dest_row = tk.Frame(left_panel, bg=BG_SURFACE)
        dest_row.pack(fill=tk.X, pady=(6, 16))

        self.var_enc_dest = tk.StringVar(value=self.config.data["vault_folder"])
        tk.Entry(
            dest_row,
            textvariable=self.var_enc_dest,
            bg=BG_INPUT,
            fg=FG_PRIMARY,
            insertbackground=FG_PRIMARY,
            relief=tk.FLAT,
            font=("Segoe UI", 9),
            highlightthickness=1,
            highlightbackground=BORDER_SUBTLE,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=6, padx=(0, 6))
        self._make_btn(dest_row, "Browse", "folder", self._browse_encrypt_dest, padx=10, pady=5).pack(side=tk.RIGHT)

        tk.Frame(left_panel, bg=BORDER_SUBTLE, height=1).pack(fill=tk.X, pady=8)

        tk.Label(
            left_panel, text="Encryption Key", bg=BG_SURFACE, fg=FG_PRIMARY, font=("Segoe UI", 10, "bold")
        ).pack(anchor="w", pady=(6, 4))

        self.var_use_session_key = tk.BooleanVar(value=False)
        self.chk_use_session = tk.Checkbutton(
            left_panel,
            text="Use active session key from RAM",
            variable=self.var_use_session_key,
            command=self._toggle_encrypt_key_inputs,
            bg=BG_SURFACE,
            fg=FG_PRIMARY,
            selectcolor=BG_INPUT,
            activebackground=BG_SURFACE,
            activeforeground=FG_PRIMARY,
            font=("Segoe UI", 9),
            cursor="hand2",
        )
        self.chk_use_session.pack(anchor="w", pady=(2, 10))

        tk.Label(left_panel, text="Key", bg=BG_SURFACE, fg=FG_SECONDARY, font=("Segoe UI", 9)).pack(anchor="w")
        self.var_enc_key1 = tk.StringVar()
        box1, self.ent_enc_key1, self.btn_eye_enc1 = self._create_key_input(left_panel, self.var_enc_key1)
        box1.pack(fill=tk.X, pady=(3, 10))

        tk.Label(left_panel, text="Confirm Key", bg=BG_SURFACE, fg=FG_SECONDARY, font=("Segoe UI", 9)).pack(anchor="w")
        self.var_enc_key2 = tk.StringVar()
        box2, self.ent_enc_key2, self.btn_eye_enc2 = self._create_key_input(left_panel, self.var_enc_key2)
        box2.pack(fill=tk.X, pady=(3, 18))

        self.btn_start_encrypt = self._make_btn(
            left_panel, "Start Encryption", "encrypt", self.start_encryption_batch, padx=14, pady=9
        )
        self.btn_start_encrypt.pack(fill=tk.X, pady=(4, 6))

        self.btn_cancel_encrypt = self._make_btn(
            left_panel, "Cancel Queue", "clear", self.cancel_encryption_batch, padx=14, pady=7
        )
        self.btn_cancel_encrypt.pack(fill=tk.X)
        self.btn_cancel_encrypt.configure(state=tk.DISABLED)

        self.lbl_enc_summary = tk.Label(
            left_panel, text="Idle", bg=BG_SURFACE, fg=FG_SECONDARY, font=("Segoe UI", 9), anchor="w", justify=tk.LEFT
        )
        self.lbl_enc_summary.pack(fill=tk.X, pady=(16, 4))

        self.enc_total_bar = ttk.Progressbar(
            left_panel, style="Neutral.Horizontal.TProgressbar", mode="determinate", maximum=100
        )
        self.enc_total_bar.pack(fill=tk.X, pady=(2, 0))

        q_top = tk.Frame(right_panel, bg=BG_SURFACE)
        q_top.pack(fill=tk.X, pady=(0, 12))

        tk.Label(
            q_top, text="Input Queue", bg=BG_SURFACE, fg=FG_PRIMARY, font=("Segoe UI", 10, "bold")
        ).pack(side=tk.LEFT)

        self._make_btn(q_top, "Clear List", "clear", self.clear_encrypt_queue, padx=10, pady=5).pack(side=tk.RIGHT, padx=4)
        self._make_btn(q_top, "Add Folder", "folder", self.add_encrypt_folder, padx=10, pady=5).pack(side=tk.RIGHT, padx=4)
        self._make_btn(q_top, "Add Files", "add", self.add_encrypt_files, padx=10, pady=5).pack(side=tk.RIGHT, padx=4)
        self._make_btn(q_top, "Largest First", "sort", lambda: self._sort_encrypt_queue("size_desc"), padx=10, pady=5).pack(side=tk.RIGHT, padx=4)

        list_wrap = tk.Frame(right_panel, bg=BG_INPUT, highlightthickness=1, highlightbackground=BORDER_SUBTLE)
        list_wrap.pack(fill=tk.BOTH, expand=True)

        self.enc_canvas = tk.Canvas(list_wrap, bg=BG_INPUT, highlightthickness=0)
        enc_scroll = tk.Scrollbar(list_wrap, orient=tk.VERTICAL, command=self.enc_canvas.yview)
        self.enc_canvas.configure(yscrollcommand=enc_scroll.set)

        enc_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.enc_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.enc_list_inner = tk.Frame(self.enc_canvas, bg=BG_INPUT)
        self.enc_canvas_win = self.enc_canvas.create_window((0, 0), window=self.enc_list_inner, anchor="nw")

        self.enc_list_inner.bind(
            "<Configure>",
            lambda e: self.enc_canvas.configure(scrollregion=self.enc_canvas.bbox("all")),
        )
        self.enc_canvas.bind(
            "<Configure>",
            lambda e: self.enc_canvas.itemconfig(self.enc_canvas_win, width=e.width),
        )

        self._refresh_encrypt_empty_placeholder()

    # -----------------------------------------------------------------
    # TAB 3: SETTINGS
    # -----------------------------------------------------------------
    def _build_settings_tab(self):
        self.frame_settings = tk.Frame(self.workspace, bg=BG_ROOT)

        self.settings_canvas = tk.Canvas(self.frame_settings, bg=BG_ROOT, highlightthickness=0)
        settings_scroll = tk.Scrollbar(self.frame_settings, orient=tk.VERTICAL, command=self.settings_canvas.yview)
        self.settings_canvas.configure(yscrollcommand=settings_scroll.set)

        settings_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.settings_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        container = tk.Frame(
            self.settings_canvas,
            bg=BG_SURFACE,
            padx=28,
            pady=24,
            highlightthickness=1,
            highlightbackground=BORDER_SUBTLE,
        )
        self.settings_canvas_win = self.settings_canvas.create_window((24, 20), window=container, anchor="nw")

        def _on_settings_canvas_cfg(event):
            w = min(max(event.width - 48, 520), 760)
            x = max(24, (event.width - w) // 2)
            self.settings_canvas.coords(self.settings_canvas_win, x, 20)
            self.settings_canvas.itemconfig(self.settings_canvas_win, width=w)

        container.bind(
            "<Configure>",
            lambda e: self.settings_canvas.configure(scrollregion=(0, 0, e.width + 48, e.height + 44)),
        )
        self.settings_canvas.bind("<Configure>", _on_settings_canvas_cfg)

        tk.Label(
            container, text="Application Settings", bg=BG_SURFACE, fg=FG_PRIMARY, font=("Segoe UI", 13, "bold")
        ).pack(anchor="w", pady=(0, 4))
        tk.Label(
            container,
            text="Preferences are saved in config.json. Keys are never stored on disk.",
            bg=BG_SURFACE,
            fg=FG_SECONDARY,
            font=("Segoe UI", 9),
        ).pack(anchor="w", pady=(0, 16))

        # Folders
        tk.Label(container, text="Default Vault Folder (Encrypted PNGs)", bg=BG_SURFACE, fg=FG_PRIMARY, font=("Segoe UI", 9, "bold")).pack(anchor="w")
        row_v = tk.Frame(container, bg=BG_SURFACE)
        row_v.pack(fill=tk.X, pady=(4, 12))
        self.var_set_vault = tk.StringVar(value=self.config.data["vault_folder"])
        tk.Entry(
            row_v, textvariable=self.var_set_vault, bg=BG_INPUT, fg=FG_PRIMARY,
            insertbackground=FG_PRIMARY, relief=tk.FLAT, font=("Segoe UI", 9),
            highlightthickness=1, highlightbackground=BORDER_SUBTLE,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=6, padx=(0, 8))
        self._make_btn(row_v, "Browse", "folder", self._browse_setting_vault, padx=10, pady=5).pack(side=tk.RIGHT)

        tk.Label(container, text="Default Input Folder (Source Images)", bg=BG_SURFACE, fg=FG_PRIMARY, font=("Segoe UI", 9, "bold")).pack(anchor="w")
        row_s = tk.Frame(container, bg=BG_SURFACE)
        row_s.pack(fill=tk.X, pady=(4, 16))
        self.var_set_source = tk.StringVar(value=self.config.data["source_folder"])
        tk.Entry(
            row_s, textvariable=self.var_set_source, bg=BG_INPUT, fg=FG_PRIMARY,
            insertbackground=FG_PRIMARY, relief=tk.FLAT, font=("Segoe UI", 9),
            highlightthickness=1, highlightbackground=BORDER_SUBTLE,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=6, padx=(0, 8))
        self._make_btn(row_s, "Browse", "folder", self._browse_setting_source, padx=10, pady=5).pack(side=tk.RIGHT)

        tk.Frame(container, bg=BORDER_SUBTLE, height=1).pack(fill=tk.X, pady=8)

        # Gallery Card Display
        tk.Label(container, text="Gallery Display", bg=BG_SURFACE, fg=FG_PRIMARY, font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(8, 6))

        self.var_show_filename = tk.BooleanVar(value=self.config.data["show_filename"])
        self.var_show_resolution = tk.BooleanVar(value=self.config.data["show_resolution"])

        for var, txt in (
            (self.var_show_filename, "Show filename below thumbnail"),
            (self.var_show_resolution, "Show resolution below thumbnail (under filename when both are enabled)"),
        ):
            tk.Checkbutton(
                container,
                text=txt,
                variable=var,
                bg=BG_SURFACE,
                fg=FG_PRIMARY,
                selectcolor=BG_INPUT,
                activebackground=BG_SURFACE,
                activeforeground=FG_PRIMARY,
                font=("Segoe UI", 9),
                cursor="hand2",
            ).pack(anchor="w", pady=2)

        sliders_row1 = tk.Frame(container, bg=BG_SURFACE)
        sliders_row1.pack(fill=tk.X, pady=(10, 8))

        self.var_card_width = tk.IntVar(value=self.config.data["card_width"])
        self.var_footer_font_size = tk.IntVar(value=self.config.data["footer_font_size"])

        for parent_row, title, var, frm, to_v, res in (
            (sliders_row1, "Gallery Card Width (px)", self.var_card_width, 200, 420, 10),
            (sliders_row1, "Gallery Footer Text Size (pt)", self.var_footer_font_size, 8, 22, 1),
        ):
            col = tk.Frame(parent_row, bg=BG_SURFACE)
            col.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 16))
            tk.Label(col, text=title, bg=BG_SURFACE, fg=FG_PRIMARY, font=("Segoe UI", 9, "bold")).pack(anchor="w")
            tk.Scale(
                col,
                from_=frm,
                to=to_v,
                resolution=res,
                orient=tk.HORIZONTAL,
                variable=var,
                bg=BG_SURFACE,
                fg=FG_PRIMARY,
                troughcolor=BG_INPUT,
                highlightthickness=0,
                activebackground=BORDER_ACTIVE,
                length=240,
            ).pack(anchor="w")

        tk.Frame(container, bg=BORDER_SUBTLE, height=1).pack(fill=tk.X, pady=8)

        # Pagination & Engine Performance
        tk.Label(container, text="Pagination & Performance", bg=BG_SURFACE, fg=FG_PRIMARY, font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(8, 6))

        self.var_images_per_page = tk.IntVar(value=self.config.data["images_per_page"])
        self.var_preload_pages = tk.IntVar(value=self.config.data["preload_pages"])
        self.var_max_threads = tk.IntVar(value=self.config.data["max_threads"])

        sliders_row2 = tk.Frame(container, bg=BG_SURFACE)
        sliders_row2.pack(fill=tk.X, pady=(4, 8))

        for title, var, frm, to_v, res in (
            ("Images Per Page", self.var_images_per_page, 6, 120, 6),
            ("Preload Pages (+/- Each Side)", self.var_preload_pages, 0, 5, 1),
        ):
            col = tk.Frame(sliders_row2, bg=BG_SURFACE)
            col.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 16))
            tk.Label(col, text=title, bg=BG_SURFACE, fg=FG_PRIMARY, font=("Segoe UI", 9, "bold")).pack(anchor="w")
            tk.Scale(
                col,
                from_=frm,
                to=to_v,
                resolution=res,
                orient=tk.HORIZONTAL,
                variable=var,
                bg=BG_SURFACE,
                fg=FG_PRIMARY,
                troughcolor=BG_INPUT,
                highlightthickness=0,
                activebackground=BORDER_ACTIVE,
                length=240,
            ).pack(anchor="w")

        sliders_row3 = tk.Frame(container, bg=BG_SURFACE)
        sliders_row3.pack(fill=tk.X, pady=(4, 10))

        col_thr = tk.Frame(sliders_row3, bg=BG_SURFACE)
        col_thr.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 16))
        tk.Label(col_thr, text="Max Parallel Decoder Threads", bg=BG_SURFACE, fg=FG_PRIMARY, font=("Segoe UI", 9, "bold")).pack(anchor="w")
        tk.Scale(
            col_thr,
            from_=1,
            to=16,
            resolution=1,
            orient=tk.HORIZONTAL,
            variable=self.var_max_threads,
            bg=BG_SURFACE,
            fg=FG_PRIMARY,
            troughcolor=BG_INPUT,
            highlightthickness=0,
            activebackground=BORDER_ACTIVE,
            length=240,
        ).pack(anchor="w")

        self.var_auto_lock_minutes = tk.IntVar(value=self.config.data["auto_lock_minutes"])
        col_lock = tk.Frame(sliders_row3, bg=BG_SURFACE)
        col_lock.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 16))
        tk.Label(col_lock, text="Auto-Lock Inactivity (Minutes, 0 = Off)", bg=BG_SURFACE, fg=FG_PRIMARY, font=("Segoe UI", 9, "bold")).pack(anchor="w")
        tk.Scale(
            col_lock,
            from_=0,
            to=60,
            resolution=5,
            orient=tk.HORIZONTAL,
            variable=self.var_auto_lock_minutes,
            bg=BG_SURFACE,
            fg=FG_PRIMARY,
            troughcolor=BG_INPUT,
            highlightthickness=0,
            activebackground=BORDER_ACTIVE,
            length=240,
        ).pack(anchor="w")

        self.var_force_cpu = tk.BooleanVar(value=self.config.data["force_cpu"])
        self.var_ask_key_startup = tk.BooleanVar(value=self.config.data["ask_key_on_startup"])
        self.var_hide_console_5s = tk.BooleanVar(value=self.config.data["hide_console_5s"])

        tk.Frame(container, bg=BORDER_SUBTLE, height=1).pack(fill=tk.X, pady=8)
        tk.Label(container, text="System & Startup", bg=BG_SURFACE, fg=FG_PRIMARY, font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(8, 6))

        for var, txt in (
            (self.var_force_cpu, "Force CPU mode (disable OpenCL GPU acceleration)"),
            (self.var_ask_key_startup, "Prompt for session key on startup"),
            (self.var_hide_console_5s, "Hide Python console window after 5 seconds (Windows)"),
        ):
            tk.Checkbutton(
                container,
                text=txt,
                variable=var,
                bg=BG_SURFACE,
                fg=FG_PRIMARY,
                selectcolor=BG_INPUT,
                activebackground=BG_SURFACE,
                activeforeground=FG_PRIMARY,
                font=("Segoe UI", 9),
                cursor="hand2",
            ).pack(anchor="w", pady=2)

        self.lbl_settings_saved = tk.Label(
            container, text="", bg=BG_SURFACE, fg=FG_OK, font=("Segoe UI", 9, "bold")
        )
        self.lbl_settings_saved.pack(anchor="w", pady=(12, 6))

        self.settings_action_bar = tk.Frame(
            container,
            bg=BG_BAR,
            padx=14,
            pady=10,
            highlightthickness=1,
            highlightbackground=BORDER_SUBTLE,
        )
        self.settings_action_bar.pack(fill=tk.X)

        self.lbl_unsaved_warning = tk.Label(
            self.settings_action_bar,
            text="All settings match saved configuration.",
            bg=BG_BAR,
            fg=FG_SECONDARY,
            font=("Segoe UI", 9, "bold"),
        )
        self.lbl_unsaved_warning.pack(side=tk.LEFT)

        self.btn_save_settings = tk.Button(
            self.settings_action_bar,
            text="  Save Changes",
            image=self.icons.get("settings", 15, FG_PRIMARY),
            compound=tk.LEFT,
            bg=BG_BTN,
            fg=FG_PRIMARY,
            activebackground=BG_BTN_HOVER,
            activeforeground="#ffffff",
            relief=tk.FLAT,
            bd=0,
            padx=14,
            pady=6,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
            command=self.save_settings,
        )
        self.btn_save_settings.pack(side=tk.RIGHT, padx=(8, 0))

        self.btn_reset_settings = self._make_btn(
            self.settings_action_bar, "Reset", "refresh", self._reset_settings, padx=12, pady=6
        )
        self.btn_reset_settings.pack(side=tk.RIGHT)
        self.btn_reset_settings.configure(state=tk.DISABLED)

        for var in (
            self.var_set_vault,
            self.var_set_source,
            self.var_show_filename,
            self.var_show_resolution,
            self.var_card_width,
            self.var_footer_font_size,
            self.var_images_per_page,
            self.var_preload_pages,
            self.var_max_threads,
            self.var_auto_lock_minutes,
            self.var_force_cpu,
            self.var_ask_key_startup,
            self.var_hide_console_5s,
        ):
            var.trace_add("write", lambda *args: self._on_setting_var_changed())

    # -----------------------------------------------------------------
    # NAVIGATION & STARTUP
    # -----------------------------------------------------------------
    def _bind_events(self):
        self.root.bind("<Escape>", self._on_escape)
        self.root.bind("<Left>", lambda e: self.navigate_focus(-1))
        self.root.bind("<Right>", lambda e: self.navigate_focus(1))
        self.root.bind("<plus>", lambda e: self.step_zoom(1.25) if self.focus_mode else None)
        self.root.bind("<equal>", lambda e: self.step_zoom(1.25) if self.focus_mode else None)
        self.root.bind("<minus>", lambda e: self.step_zoom(1.0 / 1.25) if self.focus_mode else None)
        self.root.bind("<Key-0>", lambda e: self.zoom_to_fit() if self.focus_mode else None)
        self.root.bind("<Key-1>", lambda e: self.zoom_to_100() if self.focus_mode else None)
        self.root.bind("<Control-c>", lambda e: self.copy_focus_to_clipboard() if self.focus_mode else None)
        self.root.bind("<Button-4>", lambda e: self.focus_undo() if self.focus_mode else None)
        self.root.bind("<Button-5>", lambda e: self.focus_redo() if self.focus_mode else None)
        self.root.bind("<Control-z>", lambda e: self.focus_undo() if self.focus_mode else None)
        self.root.bind("<Control-y>", lambda e: self.focus_redo() if self.focus_mode else None)
        self.root.bind_all("<MouseWheel>", self._on_global_mousewheel)
        self.root.bind_all("<Motion>", self._record_activity, add="+")
        self.root.bind_all("<KeyPress>", self._record_activity, add="+")
        self.root.bind_all("<ButtonPress>", self._record_activity, add="+")

    def _record_activity(self, event=None):
        self.last_activity_ts = time.monotonic()

    def _hide_console_window(self):
        if sys.platform != "win32" or self.shutting_down:
            return
        try:
            hwnd = ctypes.windll.kernel32.GetConsoleWindow()
            if hwnd:
                ctypes.windll.user32.ShowWindow(hwnd, 0)
        except Exception:
            pass

    def switch_tab(self, tab_id: str):
        if self.active_tab == "settings" and tab_id != "settings" and self._is_settings_dirty():
            self._flash_unsaved_warning()
            return

        if self.focus_mode:
            self.exit_focus()

        self.active_tab = tab_id
        for frame in (self.frame_gallery, self.frame_encrypt, self.frame_settings):
            frame.pack_forget()

        for tid, btn in self.tab_buttons.items():
            if tid == tab_id:
                btn.configure(bg=BG_BTN_HOVER, fg="#ffffff")
            else:
                btn.configure(bg=BG_INPUT, fg=FG_SECONDARY)

        if tab_id == "gallery":
            self.frame_gallery.pack(fill=tk.BOTH, expand=True)
        elif tab_id == "encrypt":
            self._sync_encrypt_session_checkbox()
            self.frame_encrypt.pack(fill=tk.BOTH, expand=True)
        elif tab_id == "settings":
            self._load_settings_vars_from_config()
            self.frame_settings.pack(fill=tk.BOTH, expand=True)

    def startup_prompt(self):
        os.makedirs(self.config.data["vault_folder"], exist_ok=True)
        if self.config.data["ask_key_on_startup"]:
            self.prompt_session_key()

    def prompt_session_key(self):
        dlg = KeyPromptDialog(self.root, self.config.data["vault_folder"], self.icons)
        self.root.wait_window(dlg)
        key = dlg.result
        if not key:
            return False
        self.session_key = key
        self.last_activity_ts = time.monotonic()
        self._sync_encrypt_session_checkbox()
        self.reload_gallery()
        return True

    def choose_vault_folder(self):
        initial = self.config.data["vault_folder"]
        if not os.path.isdir(initial):
            initial = os.path.expanduser("~")
        selected = filedialog.askdirectory(title="Select Vault Folder", initialdir=initial)
        if selected:
            self.config.data["vault_folder"] = selected
            self.config.save()
            self.var_set_vault.set(selected)
            self.var_enc_dest.set(selected)
            self.reload_gallery()

    def lock_vault(self, reason: str = "RAM cleared (no key loaded)"):
        if self.focus_mode:
            self.exit_focus()
        self.session_id += 1
        self.page_job_id += 1
        self.session_key = ""
        self.var_enc_key1.set("")
        self.var_enc_key2.set("")
        self.var_use_session_key.set(False)
        self._sync_encrypt_session_checkbox()

        while not self.gallery_queue.empty():
            try:
                self.gallery_queue.get_nowait()
            except queue.Empty:
                break

        self.preload_pending.clear()
        self.preload_inflight = 0
        self.current_page_pending = 0
        self.allowed_cache_paths.clear()
        self._clear_thumb_cache()

        for w in self.cards_frame.winfo_children():
            w.destroy()
        self.lbl_gallery_footer.pack_forget()
        for c in self.cards:
            c["thumb_tk"] = None
        self.cards.clear()
        self.all_files_meta.clear()
        self.filtered_files.clear()
        self.current_page = 0
        self.total_pages = 1
        self._update_pagination_ui()
        self.lbl_status.config(text=reason)

    def _clear_thumb_cache(self):
        for entry in self.thumb_cache.values():
            try:
                entry["thumb_pil"].close()
            except Exception:
                pass
        self.thumb_cache.clear()

    # -----------------------------------------------------------------
    # GALLERY LOGIC (PAGINATION + PREFETCH CACHE + SEARCH / SORT)
    # -----------------------------------------------------------------
    def _card_dims(self):
        card_w = self.config.data["card_width"]
        thumb_h = int(round(card_w * 0.585))
        show_name = self.config.data["show_filename"]
        show_res = self.config.data["show_resolution"]
        if show_name and show_res:
            footer_h = 54
        elif show_name or show_res:
            footer_h = 32
        else:
            footer_h = 0
        return card_w, thumb_h, footer_h

    def _on_search_changed(self):
        if self.search_after_id:
            self.root.after_cancel(self.search_after_id)
        self.search_after_id = self.root.after(180, self._apply_search_or_sort)

    def _set_gallery_sort(self, sort_opt: str):
        self.var_gallery_sort.set(sort_opt)
        self.btn_sort_menu.configure(text=f"  Sort: {sort_opt}")
        self.config.data["gallery_sort"] = sort_opt
        self.config.save()
        self._apply_search_or_sort()

    def _apply_search_or_sort(self):
        self.search_after_id = None
        if not self.session_key or not self.all_files_meta:
            return
        self._filter_and_sort_files()
        self.current_page = 0
        self._render_current_page()

    def _filter_and_sort_files(self):
        query = self.var_search_query.get().strip().lower()
        items = self.all_files_meta
        if query:
            items = [m for m in items if query in os.path.basename(m[0]).lower()]

        sort_mode = self.var_gallery_sort.get()
        if sort_mode == "Name (A-Z)":
            items = sorted(items, key=lambda m: os.path.basename(m[0]).lower())
        elif sort_mode == "Name (Z-A)":
            items = sorted(items, key=lambda m: os.path.basename(m[0]).lower(), reverse=True)
        elif sort_mode == "Newest Modified":
            items = sorted(items, key=lambda m: m[1], reverse=True)
        elif sort_mode == "Oldest Modified":
            items = sorted(items, key=lambda m: m[1])
        elif sort_mode == "Largest Size":
            items = sorted(items, key=lambda m: m[2], reverse=True)
        elif sort_mode == "Smallest Size":
            items = sorted(items, key=lambda m: m[2])

        self.filtered_files = [m[0] for m in items]
        per_page = self.config.data["images_per_page"]
        self.total_pages = max(1, math.ceil(len(self.filtered_files) / per_page))
        self.current_page = max(0, min(self.current_page, self.total_pages - 1))

    def change_gallery_page(self, delta: int):
        if not self.filtered_files:
            return
        new_page = max(0, min(self.total_pages - 1, self.current_page + delta))
        if new_page == self.current_page:
            return
        self.current_page = new_page
        self._render_current_page()

    def _update_pagination_ui(self):
        total_items = len(self.filtered_files)
        self.lbl_page_info.config(text=f"Page {self.current_page + 1} / {self.total_pages}  ({total_items})")
        self.btn_prev_page.configure(state=tk.NORMAL if self.current_page > 0 else tk.DISABLED)
        self.btn_next_page.configure(state=tk.NORMAL if self.current_page < self.total_pages - 1 else tk.DISABLED)

    def reload_gallery(self):
        vault_dir = self.config.data["vault_folder"]
        if not self.session_key:
            self.lbl_status.config(text="No key entered (click Key to unlock)")
            return
        if not os.path.isdir(vault_dir):
            self.lbl_status.config(text="Vault folder does not exist")
            return

        if self.focus_mode:
            self.exit_focus()

        self.session_id += 1
        self.page_job_id += 1
        self.current_normal_msg = random.choice(GALLERY_END_MESSAGES)
        self.current_noise_msg = random.choice(NOISE_END_MESSAGES)

        while not self.gallery_queue.empty():
            try:
                self.gallery_queue.get_nowait()
            except queue.Empty:
                break

        self._clear_thumb_cache()
        self.all_files_meta.clear()

        for fname in os.listdir(vault_dir):
            if fname.lower().endswith(".png"):
                full_p = os.path.join(vault_dir, fname)
                try:
                    st = os.stat(full_p)
                    self.all_files_meta.append((full_p, st.st_mtime, st.st_size))
                except Exception:
                    self.all_files_meta.append((full_p, 0.0, 0))

        self.current_page = 0
        self._filter_and_sort_files()
        self._render_current_page()

    def _render_current_page(self):
        self.page_job_id += 1
        sid = self.session_id
        pjid = self.page_job_id
        self.preload_pending.clear()
        self.preload_inflight = 0
        self.current_page_pending = 0

        for w in self.cards_frame.winfo_children():
            w.destroy()
        self.lbl_gallery_footer.pack_forget()
        for c in self.cards:
            c["thumb_tk"] = None
        self.cards.clear()

        self._update_pagination_ui()

        if not self.filtered_files:
            self.allowed_cache_paths.clear()
            self._clear_thumb_cache()
            self._update_gallery_counters()
            msg = (
                f"No images matching '{self.var_search_query.get().strip()}'."
                if self.var_search_query.get().strip()
                else f"No .png files found in:\n{self.config.data['vault_folder']}"
            )
            tk.Label(
                self.cards_frame,
                text=msg,
                bg=BG_ROOT,
                fg=FG_SECONDARY,
                font=("Segoe UI", 11),
                pady=60,
            ).pack(padx=40)
            return

        per_page = self.config.data["images_per_page"]
        radius = self.config.data["preload_pages"]
        card_w, thumb_h, footer_h = self._card_dims()

        # Compute allowed window pages and evict stale pages from RAM
        min_p = max(0, self.current_page - radius)
        max_p = min(self.total_pages - 1, self.current_page + radius)
        allowed = set()
        for p_idx in range(min_p, max_p + 1):
            s = p_idx * per_page
            e = s + per_page
            for path in self.filtered_files[s:e]:
                allowed.add(path)
        self.allowed_cache_paths = allowed

        for cached_path in list(self.thumb_cache.keys()):
            entry = self.thumb_cache[cached_path]
            if cached_path not in allowed or entry["card_w"] != card_w:
                try:
                    entry["thumb_pil"].close()
                except Exception:
                    pass
                del self.thumb_cache[cached_path]

        start_idx = self.current_page * per_page
        page_paths = self.filtered_files[start_idx : start_idx + per_page]

        to_decode_current = []
        for local_idx, path in enumerate(page_paths):
            global_idx = start_idx + local_idx
            filename = os.path.basename(path)
            card = tk.Frame(
                self.cards_frame,
                bg=BG_SURFACE,
                width=card_w,
                height=thumb_h + footer_h,
                highlightthickness=1,
                highlightbackground=BORDER_SUBTLE,
                cursor="hand2",
            )
            card.grid_propagate(False)

            lbl_img = tk.Label(card, text="Queued", bg=BG_INPUT, fg=FG_MUTED, font=("Segoe UI", 9))
            lbl_img.place(x=0, y=0, width=card_w - 2, height=thumb_h)

            max_chars = max(18, int((card_w - 22) / 7.2))
            short_name = filename if len(filename) <= max_chars else filename[: max_chars - 3] + "..."
            lbl_name = tk.Label(
                card, text=short_name, bg=BG_SURFACE, fg=FG_PRIMARY, font=("Segoe UI", 9, "bold"), anchor="w"
            )
            lbl_res = tk.Label(
                card, text="Waiting...", bg=BG_SURFACE, fg=FG_SECONDARY, font=("Segoe UI", 8), anchor="w"
            )

            for widget in (card, lbl_img, lbl_name, lbl_res):
                widget.bind("<Button-1>", lambda e, gi=global_idx: self.open_focus(gi))
                widget.bind("<Enter>", lambda e, c=card: c.configure(highlightbackground=BORDER_ACTIVE))
                widget.bind("<Leave>", lambda e, c=card: c.configure(highlightbackground=BORDER_SUBTLE))

            card_info = {
                "frame": card,
                "lbl_img": lbl_img,
                "lbl_name": lbl_name,
                "lbl_res": lbl_res,
                "thumb_tk": None,
                "status": "queued",
                "dims": "",
                "is_noise": False,
                "path": path,
            }
            self._apply_card_metadata_layout(card_info)

            if path in self.thumb_cache:
                cached = self.thumb_cache[path]
                tk_img = ImageTk.PhotoImage(cached["thumb_pil"])
                card_info["thumb_tk"] = tk_img
                card_info["status"] = "ok"
                card_info["dims"] = cached["dims"]
                card_info["is_noise"] = cached["is_noise"]
                lbl_img.config(image=tk_img, text="")
                lbl_res.config(text=cached["dims"], fg=FG_SECONDARY)
            else:
                to_decode_current.append((local_idx, path))

            self.cards.append(card_info)

        # Build preload queue in outward order: +/-1, +/-2, ...
        for d in range(1, radius + 1):
            for p_idx in (self.current_page - d, self.current_page + d):
                if 0 <= p_idx < self.total_pages:
                    s = p_idx * per_page
                    for path in self.filtered_files[s : s + per_page]:
                        if path not in self.thumb_cache:
                            self.preload_pending.append(path)

        self.current_columns = 0
        self._relayout_gallery_grid()
        self.gallery_canvas.yview_moveto(0.0)

        self.current_page_pending = len(to_decode_current)
        self._update_gallery_counters()

        for local_idx, path in to_decode_current:
            self.gallery_executor.submit(
                self._worker_thumb, sid, pjid, local_idx, path, self.session_key, card_w, thumb_h, False
            )

        if self.current_page_pending == 0:
            self._dispatch_next_preload()

    def _dispatch_next_preload(self):
        if self.shutting_down or not self.session_key or self.current_page_pending > 0:
            return
        max_thr = self.config.data["max_threads"]
        card_w, thumb_h, _ = self._card_dims()
        sid = self.session_id
        pjid = self.page_job_id
        while self.preload_inflight < max_thr and self.preload_pending:
            path = self.preload_pending.pop(0)
            if path in self.thumb_cache or path not in self.allowed_cache_paths:
                continue
            self.preload_inflight += 1
            self.gallery_executor.submit(
                self._worker_thumb, sid, pjid, -1, path, self.session_key, card_w, thumb_h, True
            )

    def _apply_card_metadata_layout(self, card_info: dict):
        card_w, thumb_h, footer_h = self._card_dims()
        show_name = self.config.data["show_filename"]
        show_res = self.config.data["show_resolution"]

        card_info["frame"].configure(width=card_w, height=thumb_h + footer_h)
        card_info["lbl_name"].place_forget()
        card_info["lbl_res"].place_forget()

        if show_name and show_res:
            card_info["lbl_name"].place(x=10, y=thumb_h + 7, width=card_w - 22)
            card_info["lbl_res"].place(x=10, y=thumb_h + 29, width=card_w - 22)
        elif show_name:
            card_info["lbl_name"].place(x=10, y=thumb_h + 7, width=card_w - 22)
        elif show_res:
            card_info["lbl_res"].place(x=10, y=thumb_h + 7, width=card_w - 22)

    def _refresh_all_cards_metadata_only(self):
        if not self.cards:
            return
        for c in self.cards:
            self._apply_card_metadata_layout(c)
        self.current_columns = 0
        self._relayout_gallery_grid()

    @staticmethod
    def _is_static_noise(pil_img: Image.Image) -> bool:
        w, h = pil_img.size
        if w < 4 or h < 4:
            return False
        cw = min(w, 512)
        ch = min(h, 512)
        x0 = (w - cw) // 2
        y0 = (h - ch) // 2
        crop = pil_img.crop((x0, y0, x0 + cw, y0 + ch))
        arr = np.asarray(crop)[..., :3]
        crop.close()

        dh = np.abs(arr[:, 1:].astype(np.int16) - arr[:, :-1].astype(np.int16))
        dv = np.abs(arr[1:, :].astype(np.int16) - arr[:-1, :].astype(np.int16))
        sep_h = float(np.mean(np.max(dh, axis=-1) > 8))
        sep_v = float(np.mean(np.max(dv, axis=-1) > 8))
        sep_ratio = 0.5 * (sep_h + sep_v)
        mean_diff = 0.5 * (float(dh.mean()) + float(dv.mean()))
        return sep_ratio > 0.95 and mean_diff > 62.0

    def _worker_thumb(self, sid: int, pjid: int, local_idx: int, path: str, key: str, card_w: int, thumb_h: int, is_preload: bool):
        if sid != self.session_id or pjid != self.page_job_id or self.shutting_down:
            if is_preload:
                self.gallery_queue.put(("preload_skip", sid, pjid, None))
            return
        if not is_preload:
            self.gallery_queue.put(("start", sid, pjid, (local_idx, None)))
        try:
            img_ram = decrypt_to_ram(path, key)
            dims = f"{img_ram.width} x {img_ram.height}"
            is_noise = self._is_static_noise(img_ram)

            img_ram.thumbnail((card_w - 2, thumb_h), Image.Resampling.LANCZOS)
            thumb_copy = img_ram.copy()
            img_ram.close()

            self.gallery_queue.put(("ok", sid, pjid, (local_idx, path, thumb_copy, dims, is_noise, card_w, is_preload)))
        except Exception as e:
            self.gallery_queue.put(("err", sid, pjid, (local_idx, str(e), is_preload)))

    def _update_gallery_counters(self):
        total_all = len(self.all_files_meta)
        page_total = len(self.cards)
        loaded = sum(1 for c in self.cards if c["status"] == "ok")
        errors = sum(1 for c in self.cards if c["status"] == "err")
        queued = page_total - loaded - errors

        txt = f"Vault: {total_all}  |  Page: {loaded}/{page_total} loaded"
        if queued > 0:
            txt += f"  |  Queued: {queued}"
        if errors:
            txt += f"  |  Errors: {errors}"
        if self.preload_pending or self.preload_inflight > 0:
            txt += f"  |  Preloading: {len(self.preload_pending) + self.preload_inflight}"
        self.lbl_status.config(text=txt)
        self._update_gallery_footer(page_total, loaded, queued)

    def _update_gallery_footer(self, total: int, loaded: int, queued: int):
        if total == 0 or queued > 0:
            self.lbl_gallery_footer.pack_forget()
            return

        noise_count = sum(1 for c in self.cards if c["status"] == "ok" and c.get("is_noise"))
        if loaded > 0 and (noise_count / loaded) > 0.95:
            self.lbl_gallery_footer.config(
                text=self.current_noise_msg,
                fg=FG_ERROR,
                font=("Segoe UI", self.config.data["footer_font_size"], "bold"),
            )
        else:
            self.lbl_gallery_footer.config(
                text=self.current_normal_msg,
                fg=FG_MUTED,
                font=("Segoe UI", self.config.data["footer_font_size"]),
            )
        self.lbl_gallery_footer.pack(fill=tk.X, pady=(6, 26))

    def _on_gallery_resize(self, event):
        self.gallery_canvas.itemconfig(self.gallery_canvas_win, width=event.width)
        self._relayout_gallery_grid(event.width)

    def _relayout_gallery_grid(self, avail_width=None):
        if not self.cards:
            return
        if avail_width is None:
            self.root.update_idletasks()
            avail_width = max(self.gallery_canvas.winfo_width(), 600)

        card_w = self.config.data["card_width"]
        cols = max(1, (avail_width - CARD_GAP) // (card_w + CARD_GAP))
        if cols == self.current_columns:
            return
        self.current_columns = cols

        for i, card in enumerate(self.cards):
            r = i // cols
            c = i % cols
            card["frame"].grid(
                row=r,
                column=c,
                padx=(CARD_GAP if c == 0 else 0, CARD_GAP),
                pady=(CARD_GAP if r == 0 else 0, CARD_GAP),
            )

    # -----------------------------------------------------------------
    # FOCUS MODE: ZOOM WITH SNAP + MIDDLE-CLICK PAN + RAM CLIPBOARD
    # -----------------------------------------------------------------
    def open_focus(self, idx: int):
        if not self.filtered_files:
            return
        self.focus_mode = True
        self.focus_index = max(0, min(idx, len(self.filtered_files) - 1))
        self.focus_undo_stack.clear()
        self.focus_redo_stack.clear()
        self.zoom_burst_start_state = None
        if self.zoom_undo_after_id:
            self.root.after_cancel(self.zoom_undo_after_id)
            self.zoom_undo_after_id = None

        self.top_bar.pack_forget()
        self.workspace.pack_forget()
        self.frame_focus.pack(fill=tk.BOTH, expand=True)
        self._load_focus_image()

    def exit_focus(self):
        self.focus_mode = False
        if self.focus_hq_after_id:
            self.root.after_cancel(self.focus_hq_after_id)
            self.focus_hq_after_id = None
        if self.zoom_undo_after_id:
            self.root.after_cancel(self.zoom_undo_after_id)
            self.zoom_undo_after_id = None
        self.focus_tk_img = None
        self.focus_canvas_item_id = None
        if self.focus_pil is not None:
            try:
                self.focus_pil.close()
            except Exception:
                pass
            self.focus_pil = None
        self.focus_canvas.delete("all")
        self.frame_focus.pack_forget()
        self.top_bar.pack(fill=tk.X)
        self.workspace.pack(fill=tk.BOTH, expand=True)

    def _current_focus_state(self):
        return (self.focus_index, self.focus_zoom, self.focus_pan_x, self.focus_pan_y)

    def _flush_zoom_undo_burst(self):
        if self.zoom_undo_after_id:
            self.root.after_cancel(self.zoom_undo_after_id)
            self.zoom_undo_after_id = None
        if self.zoom_burst_start_state is not None:
            self.focus_undo_stack.append(self.zoom_burst_start_state)
            self.focus_redo_stack.clear()
            self.zoom_burst_start_state = None

    def _push_focus_undo_now(self):
        self._flush_zoom_undo_burst()
        self.focus_undo_stack.append(self._current_focus_state())
        self.focus_redo_stack.clear()

    def _apply_focus_state(self, state):
        idx, zoom, pan_x, pan_y = state
        if idx != self.focus_index or self.focus_pil is None:
            self.focus_index = idx
            self._load_focus_image(custom_view=(zoom, pan_x, pan_y))
        else:
            self.focus_zoom = zoom
            self.focus_pan_x = pan_x
            self.focus_pan_y = pan_y
            self._render_focus_viewport(high_quality=True)

    def focus_undo(self):
        if not self.focus_mode:
            return
        self._flush_zoom_undo_burst()
        if not self.focus_undo_stack:
            return
        self.focus_redo_stack.append(self._current_focus_state())
        prev_state = self.focus_undo_stack.pop()
        self._apply_focus_state(prev_state)

    def focus_redo(self):
        if not self.focus_mode or not self.focus_redo_stack:
            return
        self._flush_zoom_undo_burst()
        self.focus_undo_stack.append(self._current_focus_state())
        next_state = self.focus_redo_stack.pop()
        self._apply_focus_state(next_state)

    def navigate_focus(self, delta: int):
        if self.focus_mode and self.filtered_files:
            self._push_focus_undo_now()
            self.focus_index = (self.focus_index + delta) % len(self.filtered_files)
            self._load_focus_image()

    def _load_focus_image(self, custom_view=None):
        path = self.filtered_files[self.focus_index]
        name = os.path.basename(path)
        self.lbl_focus_title.config(text=f"[{self.focus_index + 1}/{len(self.filtered_files)}]  {name}  (decoding...)")
        self.lbl_focus_feedback.config(text="")
        self.focus_canvas.delete("all")
        self.focus_canvas_item_id = None

        if self.focus_pil is not None:
            try:
                self.focus_pil.close()
            except Exception:
                pass
            self.focus_pil = None

        self.root.update_idletasks()

        try:
            img_ram = decrypt_to_ram(path, self.session_key)
            self.focus_pil = img_ram
            dims = f"{img_ram.width} x {img_ram.height}"
            self.lbl_focus_title.config(text=f"[{self.focus_index + 1}/{len(self.filtered_files)}]  {name}  ({dims})")
            self._compute_fit_zoom()
            if custom_view is not None:
                self.focus_zoom, self.focus_pan_x, self.focus_pan_y = custom_view
            else:
                self.focus_zoom = self.focus_fit_zoom
                self.focus_pan_x = 0.0
                self.focus_pan_y = 0.0
            self._render_focus_viewport(high_quality=True)
        except Exception as e:
            self.focus_pil = None
            cw = max(self.focus_canvas.winfo_width(), 400)
            ch = max(self.focus_canvas.winfo_height(), 300)
            self.focus_canvas.create_text(
                cw // 2,
                ch // 2,
                text=f"Failed to open '{name}':\n{e}",
                fill=FG_ERROR,
                font=("Segoe UI", 11),
                justify=tk.CENTER,
            )

    def _compute_fit_zoom(self):
        if self.focus_pil is None:
            self.focus_fit_zoom = 1.0
            return
        cw = max(self.focus_canvas.winfo_width() - 32, 100)
        ch = max(self.focus_canvas.winfo_height() - 32, 100)
        fit = min(cw / self.focus_pil.width, ch / self.focus_pil.height)
        self.focus_fit_zoom = max(0.02, fit)

    def _on_focus_canvas_resize(self, event):
        if not self.focus_mode or self.focus_pil is None:
            return
        was_fit = abs(self.focus_zoom - self.focus_fit_zoom) < 0.002
        self._compute_fit_zoom()
        if was_fit:
            self.focus_zoom = self.focus_fit_zoom
            self.focus_pan_x = 0.0
            self.focus_pan_y = 0.0
        self._render_focus_viewport(high_quality=False)
        self._schedule_hq_pass()

    def zoom_to_fit(self):
        if self.focus_pil is None:
            return
        self._push_focus_undo_now()
        self._compute_fit_zoom()
        self.focus_zoom = self.focus_fit_zoom
        self.focus_pan_x = 0.0
        self.focus_pan_y = 0.0
        self._render_focus_viewport(high_quality=True)

    def zoom_to_100(self):
        if self.focus_pil is None:
            return
        self._push_focus_undo_now()
        self.focus_zoom = 1.0
        self.focus_pan_x = 0.0
        self.focus_pan_y = 0.0
        self._render_focus_viewport(high_quality=True)

    def step_zoom(self, factor: float, anchor_x=None, anchor_y=None):
        if self.focus_pil is None:
            return

        if self.zoom_undo_after_id is None:
            self.zoom_burst_start_state = self._current_focus_state()
        else:
            self.root.after_cancel(self.zoom_undo_after_id)
        self.zoom_undo_after_id = self.root.after(350, self._flush_zoom_undo_burst)

        cw = max(self.focus_canvas.winfo_width(), 1)
        ch = max(self.focus_canvas.winfo_height(), 1)
        if anchor_x is None:
            anchor_x = cw / 2.0
        if anchor_y is None:
            anchor_y = ch / 2.0

        old_zoom = self.focus_zoom
        raw_zoom = old_zoom * factor
        min_zoom = max(0.02, min(0.25, self.focus_fit_zoom * 0.25))
        raw_zoom = max(min_zoom, min(16.0, raw_zoom))

        snapped_to_fit = False
        new_zoom = raw_zoom
        fit_tol = 0.08
        one_tol = 0.08

        crossed_fit = (old_zoom < self.focus_fit_zoom < raw_zoom) or (old_zoom > self.focus_fit_zoom > raw_zoom)
        near_fit = abs(raw_zoom - self.focus_fit_zoom) / max(self.focus_fit_zoom, 1e-6) < fit_tol

        crossed_one = (old_zoom < 1.0 < raw_zoom) or (old_zoom > 1.0 > raw_zoom)
        near_one = abs(raw_zoom - 1.0) < one_tol

        if (near_fit or crossed_fit) and abs(old_zoom - self.focus_fit_zoom) > 1e-4:
            new_zoom = self.focus_fit_zoom
            snapped_to_fit = True
        elif (near_one or crossed_one) and abs(old_zoom - 1.0) > 1e-4:
            new_zoom = 1.0

        cx = cw / 2.0 + self.focus_pan_x
        cy = ch / 2.0 + self.focus_pan_y
        img_x = (anchor_x - cx) / old_zoom
        img_y = (anchor_y - cy) / old_zoom

        self.focus_zoom = new_zoom
        if snapped_to_fit:
            self.focus_pan_x = 0.0
            self.focus_pan_y = 0.0
        else:
            new_cx = anchor_x - img_x * new_zoom
            new_cy = anchor_y - img_y * new_zoom
            self.focus_pan_x = new_cx - cw / 2.0
            self.focus_pan_y = new_cy - ch / 2.0

        self._render_focus_viewport(high_quality=False)
        self._schedule_hq_pass()

    def _on_focus_double_click(self, event):
        if self.focus_pil is None:
            return
        if abs(self.focus_zoom - self.focus_fit_zoom) < 0.01:
            self.zoom_to_100()
        else:
            self.zoom_to_fit()

    def _on_pan_start(self, event):
        if self.focus_pil is None:
            return
        self._flush_zoom_undo_burst()
        self.panning_active = True
        self.pan_start_x = event.x
        self.pan_start_y = event.y
        self.pan_orig_x = self.focus_pan_x
        self.pan_orig_y = self.focus_pan_y
        self.pan_start_state = self._current_focus_state()
        self.focus_canvas.configure(cursor="fleur")

    def _on_pan_move(self, event):
        if not self.panning_active or self.focus_pil is None:
            return
        self.focus_pan_x = self.pan_orig_x + (event.x - self.pan_start_x)
        self.focus_pan_y = self.pan_orig_y + (event.y - self.pan_start_y)

        if self.focus_canvas_item_id is not None:
            dx = self.focus_pan_x - self.buf_base_pan_x
            dy = self.focus_pan_y - self.buf_base_pan_y
            cur_x0 = self.buf_dx0 + dx
            cur_y0 = self.buf_dy0 + dy
            cur_x1 = self.buf_dx1 + dx
            cur_y1 = self.buf_dy1 + dy
            cw = max(self.focus_canvas.winfo_width(), 1)
            ch = max(self.focus_canvas.winfo_height(), 1)
            img_w, img_h = self.focus_pil.size

            exposed_clip = (
                (self.buf_ix0 > 0 and cur_x0 > 0)
                or (self.buf_iy0 > 0 and cur_y0 > 0)
                or (self.buf_ix1 < img_w and cur_x1 < cw)
                or (self.buf_iy1 < img_h and cur_y1 < ch)
            )
            if not exposed_clip:
                self.focus_canvas.coords(self.focus_canvas_item_id, cur_x0, cur_y0)
                return

        self._render_focus_viewport(high_quality=False)

    def _on_pan_end(self, event):
        if not self.panning_active:
            return
        self.panning_active = False
        self.focus_canvas.configure(cursor="crosshair")
        if self.pan_start_state is not None:
            if (
                abs(self.focus_pan_x - self.pan_start_state[2]) > 0.5
                or abs(self.focus_pan_y - self.pan_start_state[3]) > 0.5
            ):
                self.focus_undo_stack.append(self.pan_start_state)
                self.focus_redo_stack.clear()
            self.pan_start_state = None
        self._schedule_hq_pass()

    def _on_focus_right_click(self, event):
        if self.focus_pil is None:
            return
        try:
            self.focus_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.focus_menu.grab_release()

    def _schedule_hq_pass(self):
        if self.focus_hq_after_id:
            self.root.after_cancel(self.focus_hq_after_id)
        self.focus_hq_after_id = self.root.after(90, lambda: self._render_focus_viewport(high_quality=True))

    def _render_focus_viewport(self, high_quality: bool = True):
        if self.focus_pil is None:
            return

        cw = max(self.focus_canvas.winfo_width(), 1)
        ch = max(self.focus_canvas.winfo_height(), 1)
        img_w, img_h = self.focus_pil.size
        z = self.focus_zoom

        pct = int(round(z * 100))
        if abs(z - self.focus_fit_zoom) < 0.002:
            self.lbl_focus_zoom.config(text=f"Fit ({pct}%)")
        else:
            self.lbl_focus_zoom.config(text=f"{pct}%")

        disp_w = img_w * z
        disp_h = img_h * z
        left = (cw / 2.0 + self.focus_pan_x) - disp_w / 2.0
        top = (ch / 2.0 + self.focus_pan_y) - disp_h / 2.0
        right = left + disp_w
        bottom = top + disp_h

        pad = 480
        vx0 = max(0 - pad, int(math.floor(left)))
        vy0 = max(0 - pad, int(math.floor(top)))
        vx1 = min(cw + pad, int(math.ceil(right)))
        vy1 = min(ch + pad, int(math.ceil(bottom)))
        vx0 = max(vx0, -pad)
        vy0 = max(vy0, -pad)

        self.focus_canvas.delete("all")
        self.focus_canvas_item_id = None
        if vx1 <= vx0 or vy1 <= vy0:
            self.focus_tk_img = None
            return

        sx0 = max(0.0, (vx0 - left) / z)
        sy0 = max(0.0, (vy0 - top) / z)
        sx1 = min(float(img_w), (vx1 - left) / z)
        sy1 = min(float(img_h), (vy1 - top) / z)

        ix0 = max(0, int(math.floor(sx0)))
        iy0 = max(0, int(math.floor(sy0)))
        ix1 = min(img_w, max(ix0 + 1, int(math.ceil(sx1))))
        iy1 = min(img_h, max(iy0 + 1, int(math.ceil(sy1))))

        dx0 = left + ix0 * z
        dy0 = top + iy0 * z
        dx1 = left + ix1 * z
        dy1 = top + iy1 * z

        target_w = max(1, int(round(dx1 - dx0)))
        target_h = max(1, int(round(dy1 - dy0)))

        crop = self.focus_pil.crop((ix0, iy0, ix1, iy1))
        if z >= 3.0:
            resample = Image.Resampling.NEAREST
        elif high_quality:
            resample = Image.Resampling.LANCZOS
        else:
            resample = Image.Resampling.BILINEAR

        if crop.size != (target_w, target_h):
            resized = crop.resize((target_w, target_h), resample)
            crop.close()
        else:
            resized = crop

        self.focus_tk_img = ImageTk.PhotoImage(resized)
        resized.close()

        self.buf_base_pan_x = self.focus_pan_x
        self.buf_base_pan_y = self.focus_pan_y
        self.buf_dx0 = dx0
        self.buf_dy0 = dy0
        self.buf_dx1 = dx0 + target_w
        self.buf_dy1 = dy0 + target_h
        self.buf_ix0 = ix0
        self.buf_iy0 = iy0
        self.buf_ix1 = ix1
        self.buf_iy1 = iy1

        self.focus_canvas_item_id = self.focus_canvas.create_image(
            dx0, dy0, image=self.focus_tk_img, anchor="nw"
        )

    def copy_focus_to_clipboard(self):
        if self.focus_pil is None:
            return
        try:
            copy_pil_image_to_clipboard_ram(self.focus_pil)
            self.lbl_focus_feedback.config(text="Copied to clipboard (RAM)", fg=FG_OK)
            self.root.after(2200, lambda: self.lbl_focus_feedback.config(text="") if not self.shutting_down else None)
        except Exception as e:
            messagebox.showerror("Clipboard Error", f"Failed to copy image:\n{e}", parent=self.root)

    # -----------------------------------------------------------------
    # ENCRYPT TAB LOGIC
    # -----------------------------------------------------------------
    def _sync_encrypt_session_checkbox(self):
        if self.session_key:
            self.chk_use_session.configure(state=tk.NORMAL)
        else:
            self.var_use_session_key.set(False)
            self.chk_use_session.configure(state=tk.DISABLED)
        self._toggle_encrypt_key_inputs()

    def _toggle_encrypt_key_inputs(self):
        state = tk.DISABLED if self.var_use_session_key.get() else tk.NORMAL
        self.ent_enc_key1.configure(state=state)
        self.ent_enc_key2.configure(state=state)
        self.btn_eye_enc1.configure(state=state)
        self.btn_eye_enc2.configure(state=state)

    def _browse_encrypt_dest(self):
        initial = self.var_enc_dest.get().strip() or self.config.data["vault_folder"]
        if not os.path.isdir(initial):
            initial = os.path.expanduser("~")
        selected = filedialog.askdirectory(title="Select Destination Vault Folder", initialdir=initial)
        if selected:
            self.var_enc_dest.set(selected)

    def _refresh_encrypt_empty_placeholder(self):
        for w in self.enc_list_inner.winfo_children():
            w.destroy()
        if not self.encrypt_items:
            tk.Label(
                self.enc_list_inner,
                text="No images queued.\nUse 'Add Files' or 'Add Folder' to load images.",
                bg=BG_INPUT,
                fg=FG_MUTED,
                font=("Segoe UI", 10),
                pady=60,
            ).pack(fill=tk.X)

    def add_encrypt_files(self):
        if self.encrypt_running:
            return
        initial = self.config.data["source_folder"]
        if not os.path.isdir(initial):
            initial = os.path.expanduser("~")
        paths = filedialog.askopenfilenames(
            title="Select Images to Encrypt",
            initialdir=initial,
            filetypes=[("Images", "*.png *.jpg *.jpeg *.webp *.bmp"), ("All files", "*.*")],
        )
        if paths:
            self._append_encrypt_paths(paths)

    def add_encrypt_folder(self):
        if self.encrypt_running:
            return
        initial = self.config.data["source_folder"]
        if not os.path.isdir(initial):
            initial = os.path.expanduser("~")
        folder = filedialog.askdirectory(title="Select Folder of Images", initialdir=initial)
        if not folder:
            return
        exts = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
        found = sorted(
            os.path.join(folder, f)
            for f in os.listdir(folder)
            if f.lower().endswith(exts)
        )
        if found:
            self._append_encrypt_paths(found)
        else:
            messagebox.showinfo(APP_TITLE, "No supported image files found in that folder.", parent=self.root)

    def _append_encrypt_paths(self, paths):
        existing = {item["path"] for item in self.encrypt_items}
        added = False
        for p in paths:
            if p not in existing:
                if not self.encrypt_items:
                    for w in self.enc_list_inner.winfo_children():
                        w.destroy()

                self.encrypt_uid_counter += 1
                uid = self.encrypt_uid_counter
                try:
                    fsize = os.path.getsize(p)
                except Exception:
                    fsize = 0

                row = tk.Frame(
                    self.enc_list_inner,
                    bg=BG_SURFACE,
                    padx=12,
                    pady=8,
                    highlightthickness=1,
                    highlightbackground=BORDER_SUBTLE,
                )

                lbl_name = tk.Label(
                    row,
                    text=os.path.basename(p),
                    bg=BG_SURFACE,
                    fg=FG_PRIMARY,
                    font=("Segoe UI", 9, "bold"),
                    anchor="w",
                )
                lbl_name.pack(side=tk.LEFT, fill=tk.X, expand=True)

                item_dict = {
                    "uid": uid,
                    "path": p,
                    "size": fsize,
                    "row": row,
                    "lbl_stage": None,
                    "pbar": None,
                    "btn_up": None,
                    "btn_dn": None,
                    "btn_rm": None,
                    "errored": False,
                }

                btn_rm = self._make_btn(
                    row, "", "clear", lambda it=item_dict: self._remove_encrypt_item(it), padx=6, pady=4, bg=BG_BTN
                )
                btn_rm.pack(side=tk.RIGHT, padx=(4, 0))

                btn_dn = self._make_btn(
                    row, "", "arrow_down", lambda it=item_dict: self._move_encrypt_item(it, 1), padx=6, pady=4, bg=BG_BTN
                )
                btn_dn.pack(side=tk.RIGHT, padx=(2, 0))

                btn_up = self._make_btn(
                    row, "", "arrow_up", lambda it=item_dict: self._move_encrypt_item(it, -1), padx=6, pady=4, bg=BG_BTN
                )
                btn_up.pack(side=tk.RIGHT, padx=(8, 0))

                lbl_stage = tk.Label(
                    row,
                    text="Pending",
                    bg=BG_SURFACE,
                    fg=FG_SECONDARY,
                    font=("Segoe UI", 8),
                    width=22,
                    anchor="e",
                )
                lbl_stage.pack(side=tk.RIGHT, padx=(10, 4))

                pbar = ttk.Progressbar(
                    row,
                    style="Neutral.Horizontal.TProgressbar",
                    mode="determinate",
                    maximum=100,
                    length=260,
                )
                pbar.pack(side=tk.RIGHT, padx=(10, 0))

                item_dict["lbl_stage"] = lbl_stage
                item_dict["pbar"] = pbar
                item_dict["btn_up"] = btn_up
                item_dict["btn_dn"] = btn_dn
                item_dict["btn_rm"] = btn_rm

                row.pack(fill=tk.X, padx=8, pady=(8, 0))
                self.encrypt_items.append(item_dict)
                added = True

        if added:
            self.lbl_enc_summary.config(text=f"Ready: {len(self.encrypt_items)} file(s) queued", fg=FG_SECONDARY)

    def _repack_encrypt_rows(self):
        for item in self.encrypt_items:
            item["row"].pack_forget()
        for item in self.encrypt_items:
            item["row"].pack(fill=tk.X, padx=8, pady=(8, 0))

    def _move_encrypt_item(self, item: dict, delta: int):
        if self.encrypt_running or item not in self.encrypt_items:
            return
        idx = self.encrypt_items.index(item)
        new_idx = idx + delta
        if 0 <= new_idx < len(self.encrypt_items):
            self.encrypt_items[idx], self.encrypt_items[new_idx] = (
                self.encrypt_items[new_idx],
                self.encrypt_items[idx],
            )
            self._repack_encrypt_rows()

    def _remove_encrypt_item(self, item: dict):
        if self.encrypt_running or item not in self.encrypt_items:
            return
        self.encrypt_items.remove(item)
        item["row"].destroy()
        if not self.encrypt_items:
            self._refresh_encrypt_empty_placeholder()
            self.lbl_enc_summary.config(text="Idle", fg=FG_SECONDARY)
        else:
            self.lbl_enc_summary.config(text=f"Ready: {len(self.encrypt_items)} file(s) queued", fg=FG_SECONDARY)

    def _sort_encrypt_queue(self, mode: str):
        if self.encrypt_running or len(self.encrypt_items) < 2:
            return
        if mode == "size_desc":
            self.encrypt_items.sort(key=lambda it: it["size"], reverse=True)
        else:
            self.encrypt_items.sort(key=lambda it: os.path.basename(it["path"]).lower())
        self._repack_encrypt_rows()

    def clear_encrypt_queue(self):
        if self.encrypt_running:
            return
        self.encrypt_items.clear()
        self.enc_total_bar["value"] = 0
        self.lbl_enc_summary.config(text="Idle", fg=FG_SECONDARY)
        self._refresh_encrypt_empty_placeholder()

    def _set_encrypt_row_controls_state(self, state):
        for item in self.encrypt_items:
            item["btn_up"].configure(state=state)
            item["btn_dn"].configure(state=state)
            item["btn_rm"].configure(state=state)

    def start_encryption_batch(self):
        if self.encrypt_running:
            return
        if not self.encrypt_items:
            messagebox.showwarning(APP_TITLE, "Add at least one image to the queue first.", parent=self.root)
            return

        pending_items = [(item["uid"], item["path"]) for item in self.encrypt_items if not item["errored"]]
        if not pending_items:
            self.lbl_enc_summary.config(text="No valid pending items remaining in queue", fg=FG_ERROR)
            return

        dest_dir = self.var_enc_dest.get().strip()
        if not dest_dir:
            messagebox.showwarning(APP_TITLE, "Please specify a destination folder.", parent=self.root)
            return

        if self.var_use_session_key.get():
            if not self.session_key:
                messagebox.showerror(APP_TITLE, "No active session key in RAM.", parent=self.root)
                return
            key = self.session_key
        else:
            k1 = self.var_enc_key1.get()
            k2 = self.var_enc_key2.get()
            if not k1:
                messagebox.showwarning(APP_TITLE, "Please enter an encryption key.", parent=self.root)
                return
            if k1 != k2:
                messagebox.showerror(APP_TITLE, "The two key fields do not match.", parent=self.root)
                return
            key = k1

        os.makedirs(dest_dir, exist_ok=True)
        self.encrypt_running = True
        self.encrypt_cancel_requested = False
        self.btn_start_encrypt.configure(state=tk.DISABLED)
        self.btn_cancel_encrypt.configure(state=tk.NORMAL)
        self._set_encrypt_row_controls_state(tk.DISABLED)
        self.enc_total_bar["value"] = 0
        self.lbl_enc_summary.config(text=f"Starting batch ({len(pending_items)} item(s))...", fg=FG_SECONDARY)

        for item in self.encrypt_items:
            if not item["errored"]:
                item["pbar"]["value"] = 0
                item["lbl_stage"].config(text="Waiting...", fg=FG_SECONDARY)

        threading.Thread(
            target=self._encrypt_worker,
            args=(pending_items, dest_dir, key),
            daemon=True,
        ).start()

    def cancel_encryption_batch(self):
        if self.encrypt_running:
            self.encrypt_cancel_requested = True
            self.lbl_enc_summary.config(text="Stopping after current image...")

    def _encrypt_worker(self, items_snapshot, dest_dir: str, key: str):
        total = len(items_snapshot)
        ok_count = 0
        err_count = 0
        t_start = time.perf_counter()
        seen_outputs = set()

        for step, (uid, src_path) in enumerate(items_snapshot, start=1):
            if self.shutting_down or self.encrypt_cancel_requested:
                break

            base_name = os.path.splitext(os.path.basename(src_path))[0]
            out_path = os.path.join(dest_dir, f"{base_name}.png")
            norm_out = os.path.normcase(os.path.abspath(out_path))
            t0 = time.perf_counter()

            if not os.path.isfile(src_path):
                self.encrypt_queue.put(("item_err", uid, 0, "Error: Source missing"))
                err_count += 1
            elif norm_out in seen_outputs:
                self.encrypt_queue.put(("item_err", uid, 0, "Error: Duplicate in queue"))
                err_count += 1
            elif os.path.isfile(out_path):
                self.encrypt_queue.put(("item_err", uid, 0, "Error: Already in gallery"))
                err_count += 1
            else:
                seen_outputs.add(norm_out)
                try:
                    def on_prog(pct, stage, u=uid):
                        self.encrypt_queue.put(("prog", u, pct, stage))

                    encrypt_image(src_path, out_path, key, callback=on_prog)
                    dt = time.perf_counter() - t0
                    self.encrypt_queue.put(("item_ok", uid, 100, f"Saved ({dt:.2f}s)"))
                    ok_count += 1
                except Exception as e:
                    self.encrypt_queue.put(("item_err", uid, 0, f"Error: {str(e)[:20]}"))
                    err_count += 1

            overall_pct = int(round((step / total) * 100))
            self.encrypt_queue.put(("overall", step, total, overall_pct))

        dt_total = time.perf_counter() - t_start
        self.encrypt_queue.put(("done", ok_count, err_count, (dt_total, dest_dir)))

    # -----------------------------------------------------------------
    # SETTINGS LOGIC
    # -----------------------------------------------------------------
    def _browse_setting_vault(self):
        selected = filedialog.askdirectory(title="Select Default Vault Folder", initialdir=self.var_set_vault.get() or os.path.expanduser("~"))
        if selected:
            self.var_set_vault.set(selected)

    def _browse_setting_source(self):
        selected = filedialog.askdirectory(title="Select Default Input Folder", initialdir=self.var_set_source.get() or os.path.expanduser("~"))
        if selected:
            self.var_set_source.set(selected)

    def _load_settings_vars_from_config(self):
        self._suspend_settings_trace = True
        try:
            self.var_set_vault.set(self.config.data["vault_folder"])
            self.var_set_source.set(self.config.data["source_folder"])
            self.var_show_filename.set(self.config.data["show_filename"])
            self.var_show_resolution.set(self.config.data["show_resolution"])
            self.var_card_width.set(self.config.data["card_width"])
            self.var_footer_font_size.set(self.config.data["footer_font_size"])
            self.var_images_per_page.set(self.config.data["images_per_page"])
            self.var_preload_pages.set(self.config.data["preload_pages"])
            self.var_max_threads.set(self.config.data["max_threads"])
            self.var_auto_lock_minutes.set(self.config.data["auto_lock_minutes"])
            self.var_force_cpu.set(self.config.data["force_cpu"])
            self.var_ask_key_startup.set(self.config.data["ask_key_on_startup"])
            self.var_hide_console_5s.set(self.config.data["hide_console_5s"])
        finally:
            self._suspend_settings_trace = False
        self._update_settings_dirty_ui()

    def _is_settings_dirty(self) -> bool:
        try:
            return (
                self.var_set_vault.get().strip() != self.config.data["vault_folder"]
                or self.var_set_source.get().strip() != self.config.data["source_folder"]
                or bool(self.var_show_filename.get()) != bool(self.config.data["show_filename"])
                or bool(self.var_show_resolution.get()) != bool(self.config.data["show_resolution"])
                or int(self.var_card_width.get()) != int(self.config.data["card_width"])
                or int(self.var_footer_font_size.get()) != int(self.config.data["footer_font_size"])
                or int(self.var_images_per_page.get()) != int(self.config.data["images_per_page"])
                or int(self.var_preload_pages.get()) != int(self.config.data["preload_pages"])
                or int(self.var_max_threads.get()) != int(self.config.data["max_threads"])
                or int(self.var_auto_lock_minutes.get()) != int(self.config.data["auto_lock_minutes"])
                or bool(self.var_force_cpu.get()) != bool(self.config.data["force_cpu"])
                or bool(self.var_ask_key_startup.get()) != bool(self.config.data["ask_key_on_startup"])
                or bool(self.var_hide_console_5s.get()) != bool(self.config.data["hide_console_5s"])
            )
        except Exception:
            return False

    def _on_setting_var_changed(self):
        if self._suspend_settings_trace:
            return
        self._update_settings_dirty_ui()

    def _update_settings_dirty_ui(self):
        dirty = self._is_settings_dirty()
        self.settings_dirty = dirty
        if dirty:
            self.settings_action_bar.configure(bg=BG_DANGER_BAR, highlightbackground=BG_DANGER_HOVER)
            self.lbl_unsaved_warning.configure(
                text="Careful! You have unsaved changes.",
                bg=BG_DANGER_BAR,
                fg=FG_ERROR_SOFT,
            )
            self.btn_save_settings.configure(bg=BG_DANGER_HOVER, fg="#ffffff", activebackground="#ef4444")
            self.btn_reset_settings.configure(state=tk.NORMAL)
        else:
            self.settings_action_bar.configure(bg=BG_BAR, highlightbackground=BORDER_SUBTLE)
            self.lbl_unsaved_warning.configure(
                text="All settings match saved configuration.",
                bg=BG_BAR,
                fg=FG_SECONDARY,
            )
            self.btn_save_settings.configure(bg=BG_BTN, fg=FG_PRIMARY, activebackground=BG_BTN_HOVER)
            self.btn_reset_settings.configure(state=tk.DISABLED)

    def _flash_unsaved_warning(self):
        self.settings_action_bar.configure(bg=BG_DANGER, highlightbackground="#ffffff")
        self.lbl_unsaved_warning.configure(
            text="Save or Reset your changes before leaving Settings!",
            bg=BG_DANGER,
            fg="#ffffff",
        )
        self.root.after(420, lambda: self._update_settings_dirty_ui() if not self.shutting_down else None)

    def _reset_settings(self):
        self.lbl_settings_saved.config(text="")
        self._load_settings_vars_from_config()

    def save_settings(self):
        old_vault = self.config.data["vault_folder"]
        old_width = self.config.data["card_width"]
        old_per_page = self.config.data["images_per_page"]
        old_preload = self.config.data["preload_pages"]
        old_threads = self.config.data["max_threads"]

        new_vault = self.var_set_vault.get().strip() or old_vault
        new_source = self.var_set_source.get().strip() or self.config.data["source_folder"]
        new_width = max(200, min(420, int(self.var_card_width.get())))
        new_footer_sz = max(8, min(22, int(self.var_footer_font_size.get())))
        new_per_page = max(6, min(120, int(self.var_images_per_page.get())))
        new_preload = max(0, min(5, int(self.var_preload_pages.get())))
        new_threads = max(1, min(16, int(self.var_max_threads.get())))
        new_auto_lock = max(0, min(120, int(self.var_auto_lock_minutes.get())))
        new_force_cpu = bool(self.var_force_cpu.get())

        self.config.data["vault_folder"] = new_vault
        self.config.data["source_folder"] = new_source
        self.config.data["show_filename"] = bool(self.var_show_filename.get())
        self.config.data["show_resolution"] = bool(self.var_show_resolution.get())
        self.config.data["card_width"] = new_width
        self.config.data["footer_font_size"] = new_footer_sz
        self.config.data["images_per_page"] = new_per_page
        self.config.data["preload_pages"] = new_preload
        self.config.data["max_threads"] = new_threads
        self.config.data["auto_lock_minutes"] = new_auto_lock
        self.config.data["force_cpu"] = new_force_cpu
        self.config.data["ask_key_on_startup"] = bool(self.var_ask_key_startup.get())
        self.config.data["hide_console_5s"] = bool(self.var_hide_console_5s.get())
        self.config.save()

        set_force_cpu(new_force_cpu)
        self.lbl_engine_badge.configure(
            text=get_engine_name(),
            fg=FG_OK if is_gpu_active() else FG_SECONDARY,
        )

        if new_threads != old_threads:
            try:
                self.gallery_executor.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass
            self.gallery_executor = ThreadPoolExecutor(max_workers=new_threads)

        self.var_enc_dest.set(new_vault)
        self._load_settings_vars_from_config()

        if self.session_key:
            if new_vault != old_vault or new_width != old_width:
                self.reload_gallery()
            elif new_per_page != old_per_page or new_preload != old_preload:
                self._filter_and_sort_files()
                self._render_current_page()
            else:
                self._refresh_all_cards_metadata_only()
                self._update_gallery_counters()

        self.lbl_settings_saved.config(text="Settings saved", fg=FG_OK)
        self.root.after(2200, lambda: self.lbl_settings_saved.config(text="") if not self.shutting_down else None)

    # -----------------------------------------------------------------
    # GLOBAL EVENTS & UI QUEUE POLLING
    # -----------------------------------------------------------------
    def _on_global_mousewheel(self, event):
        self._record_activity()
        if self.focus_mode:
            if self.focus_pil is not None:
                factor = 1.15 if event.delta > 0 else (1.0 / 1.15)
                cx = event.x_root - self.focus_canvas.winfo_rootx()
                cy = event.y_root - self.focus_canvas.winfo_rooty()
                self.step_zoom(factor, anchor_x=cx, anchor_y=cy)
        elif self.active_tab == "gallery":
            top, bottom = self.gallery_canvas.yview()
            if (bottom - top) >= 1.0:
                return
            if event.delta > 0 and top <= 0.0:
                return
            if event.delta < 0 and bottom >= 1.0:
                return
            self.gallery_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        elif self.active_tab == "encrypt":
            top, bottom = self.enc_canvas.yview()
            if (bottom - top) >= 1.0:
                return
            if event.delta > 0 and top <= 0.0:
                return
            if event.delta < 0 and bottom >= 1.0:
                return
            self.enc_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        elif self.active_tab == "settings":
            top, bottom = self.settings_canvas.yview()
            if (bottom - top) >= 1.0:
                return
            if event.delta > 0 and top <= 0.0:
                return
            if event.delta < 0 and bottom >= 1.0:
                return
            self.settings_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def _on_escape(self, event):
        if self.focus_mode:
            self.exit_focus()

    def _find_encrypt_item_by_uid(self, uid: int):
        for item in self.encrypt_items:
            if item["uid"] == uid:
                return item
        return None

    def _poll_queues(self):
        if self.shutting_down:
            return

        # Auto-lock check
        auto_mins = self.config.data["auto_lock_minutes"]
        if auto_mins > 0 and self.session_key:
            if (time.monotonic() - self.last_activity_ts) >= (auto_mins * 60):
                self.lock_vault(reason=f"Auto-locked after {auto_mins} min of inactivity")

        # 1. Gallery thumbnails & page cache
        processed = 0
        count_changed = False
        while processed < 8:
            try:
                kind, sid, pjid, payload = self.gallery_queue.get_nowait()
            except queue.Empty:
                break

            processed += 1
            if kind == "preload_skip":
                if sid == self.session_id and pjid == self.page_job_id:
                    self.preload_inflight = max(0, self.preload_inflight - 1)
                continue

            if sid != self.session_id or pjid != self.page_job_id:
                if kind in ("ok", "err") and isinstance(payload, tuple) and payload[-1]:
                    self.preload_inflight = max(0, self.preload_inflight - 1)
                if kind == "ok" and isinstance(payload, tuple):
                    try:
                        payload[2].close()
                    except Exception:
                        pass
                continue

            if kind == "start":
                local_idx, _ = payload
                if 0 <= local_idx < len(self.cards):
                    card = self.cards[local_idx]
                    card["status"] = "decoding"
                    card["lbl_img"].config(text="Decoding...", fg=FG_PRIMARY)
                    card["lbl_res"].config(text="Processing in RAM...")
            elif kind == "ok":
                local_idx, path, thumb_pil, dims, is_noise, c_w, is_preload = payload
                if path in self.allowed_cache_paths:
                    old = self.thumb_cache.get(path)
                    if old:
                        try:
                            old["thumb_pil"].close()
                        except Exception:
                            pass
                    self.thumb_cache[path] = {
                        "thumb_pil": thumb_pil,
                        "dims": dims,
                        "is_noise": is_noise,
                        "card_w": c_w,
                    }
                else:
                    try:
                        thumb_pil.close()
                    except Exception:
                        pass

                if is_preload:
                    self.preload_inflight = max(0, self.preload_inflight - 1)
                else:
                    self.current_page_pending = max(0, self.current_page_pending - 1)
                    if 0 <= local_idx < len(self.cards):
                        card = self.cards[local_idx]
                        tk_img = ImageTk.PhotoImage(thumb_pil)
                        card["thumb_tk"] = tk_img
                        card["status"] = "ok"
                        card["dims"] = dims
                        card["is_noise"] = is_noise
                        card["lbl_img"].config(image=tk_img, text="")
                        card["lbl_res"].config(text=dims, fg=FG_SECONDARY)
                count_changed = True
            elif kind == "err":
                local_idx, err_msg, is_preload = payload
                if is_preload:
                    self.preload_inflight = max(0, self.preload_inflight - 1)
                else:
                    self.current_page_pending = max(0, self.current_page_pending - 1)
                    if 0 <= local_idx < len(self.cards):
                        card = self.cards[local_idx]
                        card["status"] = "err"
                        card["lbl_img"].config(text="Decode error", fg=FG_ERROR)
                        card["lbl_res"].config(text=err_msg[:32], fg=FG_ERROR)
                count_changed = True

        if count_changed:
            self._update_gallery_counters()
            if self.current_page_pending == 0:
                self._dispatch_next_preload()

        # 2. Encrypt batch updates (matched safely by item uid)
        while True:
            try:
                msg = self.encrypt_queue.get_nowait()
            except queue.Empty:
                break

            kind = msg[0]
            if kind == "prog":
                _, uid, pct, stage = msg
                item = self._find_encrypt_item_by_uid(uid)
                if item:
                    item["pbar"]["value"] = pct
                    item["lbl_stage"].config(text=stage, fg=FG_PRIMARY)
            elif kind == "item_ok":
                _, uid, pct, stage = msg
                item = self._find_encrypt_item_by_uid(uid)
                if item:
                    item["pbar"]["value"] = pct
                    item["lbl_stage"].config(text=stage, fg=FG_OK)
            elif kind == "item_err":
                _, uid, pct, stage = msg
                item = self._find_encrypt_item_by_uid(uid)
                if item:
                    item["errored"] = True
                    item["pbar"]["value"] = pct
                    item["row"].configure(highlightbackground=BG_DANGER)
                    item["lbl_stage"].config(text=stage, fg=FG_ERROR)
            elif kind == "overall":
                _, done_n, total_n, pct = msg
                self.enc_total_bar["value"] = pct
                self.lbl_enc_summary.config(text=f"Processing: {done_n} / {total_n} ({pct}%)", fg=FG_SECONDARY)
            elif kind == "done":
                _, ok_n, err_n, (dt_total, dest_dir) = msg
                self.encrypt_running = False
                self.btn_start_encrypt.configure(state=tk.NORMAL)
                self.btn_cancel_encrypt.configure(state=tk.DISABLED)
                self._set_encrypt_row_controls_state(tk.NORMAL)
                self.var_enc_key1.set("")
                self.var_enc_key2.set("")
                status = f"Finished in {dt_total:.2f}s | OK: {ok_n} | Errors: {err_n}"
                if self.encrypt_cancel_requested:
                    status = f"Cancelled | OK: {ok_n} | Errors: {err_n}"
                summary_fg = FG_ERROR if err_n > 0 and ok_n == 0 else FG_OK if err_n == 0 else FG_SECONDARY
                self.lbl_enc_summary.config(text=status, fg=summary_fg)

                if self.session_key and os.path.normpath(dest_dir) == os.path.normpath(self.config.data["vault_folder"]):
                    self.reload_gallery()

        self.root.after(30, self._poll_queues)

    def exit_and_clear(self):
        self.shutting_down = True
        try:
            self.config.data["window_geometry"] = self.root.geometry()
            self.config.save()
        except Exception:
            pass

        self.lock_vault()
        try:
            self.gallery_executor.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
        self.root.destroy()


if __name__ == "__main__":
    enable_windows_dpi_awareness()
    root = tk.Tk()
    app = FourFloatingPointApp(root)
    root.mainloop()
