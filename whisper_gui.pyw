# -*- coding: utf-8 -*-
"""
Whisper文字起こし(画面版)

このセットはMITライセンスで提供しています。
Copyright (c) 2026 i-hinto(くわしくはLICENSE)

録音を「ファイルを開く」画面で選び、ボタンで文字起こしをする。
処理中は、録音全体の波形と、いま処理している場所の周波数(スペアナ)を表示し、
音が入っているところを処理しているかを目で確かめられるようにする。

・文字起こしの設定は transcribe_fw_cpu_verbatim.py と同じ
  (faster-whisper、large-v3、CPU・int8、日本語、重複防止)
・出力は録音と同じフォルダの「元の名前_文字起こし.txt」。同じ名前があれば (1)(2)… を付ける
・「時刻を消す」は、行頭の [0:00:00 - 0:00:05] を消した「元の名前_時刻なし.txt」を作る
・処理中はパソコンがスリープしないようにする(終わったら元に戻す)
・「Whisper文字起こしVer1.1.bat」が自動で入れる Python 3.13.17 + faster-whisper 1.2.1 / av 18.1.1 で動かす
"""
import os
import queue
import re
import subprocess
import sys
import threading
import time
import traceback
import faulthandler
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

import numpy as np

APP_VERSION = "Ver1.1(2026-11-29 15:40版)"
MODEL_NAME = "large-v3"
INITIAL_PROMPT = "日本語の会話の録音です。"
SR = 16000                      # faster-whisper が扱う音声のサンプリング周波数
# 読める形式(faster-whisper が使う PyAV/FFmpeg で読めるもの。動画の場合は音声だけを使う)
AUDIO_EXTS = (".mp3", ".m4a", ".wav", ".wma", ".aac", ".flac", ".ogg", ".opus",
              ".mp4", ".mov", ".m4v", ".webm", ".mkv", ".3gp")
AUDIO_TYPES = [("録音・動画ファイル", " ".join("*" + e for e in AUDIO_EXTS)),
               ("すべてのファイル", "*.*")]
TS_LINE = re.compile(r"^\[\d+:\d{2}:\d{2} - \d+:\d{2}:\d{2}\] ?")

WAVE_W, WAVE_H = 760, 90        # 波形の大きさ
SPEC_W, SPEC_H = 760, 120       # 音の動き(スペクトラムアナライザー)の大きさ
N_BARS = 96                     # 周波数帯の数(波の細かさ)
FFT_N = 2048

# 色(明るい背景に、青・赤・黄をバランスよく使う)
WHITE = "#FFFFFF"
PANEL = "#F2F6FC"               # 波形などの下地(ごく薄い青)
TEXT = "#1F2933"
SUB = "#5B6775"
BLUE, BLUE_D = "#1E6FD9", "#1557AE"
RED, RED_D = "#E0453A", "#B9342B"
YELLOW, YELLOW_D = "#F5B700", "#D69F00"
GRAY, GRAY_D = "#E3E8EF", "#CDD4DE"
DISABLED = "#C9CED6"
OFF_FILL, OFF_TEXT = "#EEF1F5", "#A3ABB6"   # 押せないボタンの色
LIGHT_BLUE = "#E6F0FC"                      # 白いボタンにマウスを乗せたときの色
WAVE_TODO = "#B8C7DC"
GRID = "#C9D3E0"                # 目盛りの点線           # まだ処理していない部分の波形


# ---------- 計算だけの部品(画面とは関係ない) ----------

def fmt(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600:d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def unused_path(path: Path) -> Path:
    """同じ名前のファイルがあれば、(1)(2)…を付けた、まだない名前を返す。"""
    if not path.exists():
        return path
    i = 1
    while True:
        cand = path.with_name(f"{path.stem}({i}){path.suffix}")
        if not cand.exists():
            return cand
        i += 1


def envelope(audio: np.ndarray, width: int) -> np.ndarray:
    """波形を width 本の縦線(各列の最大の振れ幅)にまとめる。"""
    if audio.size == 0:
        return np.zeros(width)
    n = audio.size // width
    if n == 0:
        out = np.zeros(width)
        out[: audio.size] = np.abs(audio)
        return out
    return np.abs(audio[: n * width]).reshape(width, n).max(axis=1)


_FREQS = np.fft.rfftfreq(FFT_N, 1 / SR)
_EDGES = np.geomspace(90, 7600, N_BARS + 1)
_CENTERS = np.sqrt(_EDGES[:-1] * _EDGES[1:])
_BANDS = [(np.searchsorted(_FREQS, lo), np.searchsorted(_FREQS, hi)) for lo, hi in zip(_EDGES[:-1], _EDGES[1:])]
_WIN = np.hanning(FFT_N)
STANDARD_RATE = 200              # 話す速さの標準(毎分の文字数)
VOICE_LO, VOICE_HI = 300, 3400   # 人の声のおもな高さ(Hz)。色分けに使う
_N_LO = int(np.sum(_CENTERS < VOICE_LO))
_N_MID = int(np.sum(_CENTERS <= VOICE_HI))
BAND_BLUE, BAND_YELLOW, BAND_RED = (0, _N_LO), (_N_LO, _N_MID), (_N_MID, N_BARS)   # 色ごとの帯の範囲


def spectrum(audio: np.ndarray, pos: int, frames: int = 3) -> np.ndarray:
    """pos(サンプル位置)から約0.4秒の周波数の強さを 0〜1 の N_BARS 本で返す。
    短い区間を3つ平均して、動きをなめらかにする。"""
    mag = np.zeros(FFT_N // 2 + 1)
    for k in range(frames):
        chunk = audio[pos + k * FFT_N: pos + (k + 1) * FFT_N]
        if chunk.size < FFT_N:
            chunk = np.pad(chunk, (0, FFT_N - chunk.size))
        mag += np.abs(np.fft.rfft(chunk * _WIN)) / (FFT_N / 4)
    mag /= frames
    bars = np.empty(N_BARS)
    for i, (a, b) in enumerate(_BANDS):
        # 低い音の帯は細いので、近くの値から補って求める
        bars[i] = mag[a:b].mean() if b - a >= 2 else np.interp(_CENTERS[i], _FREQS, mag)
    db = 20 * np.log10(bars + 1e-9)
    return np.clip((db + 80) / 65, 0, 1)        # -80dB〜-15dB を 0〜1 に


def strip_timestamps(src: Path) -> Path:
    """行頭の時刻を消したファイルを、元のファイルの隣に作る。元のファイルは変えない。"""
    text = src.read_text(encoding="utf-8")
    lines = [TS_LINE.sub("", line) for line in text.splitlines()]
    stem = src.stem[: -len("_文字起こし")] if src.stem.endswith("_文字起こし") else src.stem
    out = unused_path(src.with_name(stem + "_時刻なし.txt"))
    with open(out, "x", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return out


def keep_awake(on: bool) -> None:
    """Windowsで、処理中にスリープしないようにする(on=False で元に戻す)。"""
    if sys.platform != "win32":
        return
    import ctypes
    ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
    flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0)
    ctypes.windll.kernel32.SetThreadExecutionState(flags)


def enable_drop(root, on_drop) -> bool:
    """Windowsで、この画面にファイルをドラッグして落とせるようにする(追加の部品は使わない)。
    うまく設定できなかったときは False を返す(その場合もボタンでは選べる)。"""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        user32, shell32 = ctypes.windll.user32, ctypes.windll.shell32
        root.update_idletasks()
        hwnd = user32.GetParent(root.winfo_id())          # 画面の外枠の窓
        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        set_proc = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
        set_proc.restype = ctypes.c_void_p
        set_proc.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
        user32.CallWindowProcW.restype = LRESULT
        user32.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT,
                                           wintypes.WPARAM, wintypes.LPARAM]
        shell32.DragQueryFileW.restype = wintypes.UINT
        shell32.DragQueryFileW.argtypes = [ctypes.c_void_p, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
        shell32.DragFinish.argtypes = [ctypes.c_void_p]
        shell32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]
        WM_DROPFILES, GWLP_WNDPROC = 0x0233, -4
        old = [None]

        def proc(h, msg, wp, lp):
            if msg == WM_DROPFILES:
                # ここでは名前を受け取るだけにして、画面の操作はしない
                # (画面の処理の途中に割りこむと、画面ごと落ちることがあるため)
                try:
                    files = []
                    for i in range(shell32.DragQueryFileW(wp, 0xFFFFFFFF, None, 0)):
                        n = shell32.DragQueryFileW(wp, i, None, 0)
                        buf = ctypes.create_unicode_buffer(n + 1)
                        shell32.DragQueryFileW(wp, i, buf, n + 1)
                        files.append(buf.value)
                    shell32.DragFinish(wp)
                    on_drop(files)            # 箱に入れるだけ。取り出すのは tick()
                except Exception:
                    pass
                return 0
            return user32.CallWindowProcW(old[0], h, msg, wp, lp)

        callback = WNDPROC(proc)
        root._drop_callback = callback                    # 消えないように持っておく
        old[0] = set_proc(hwnd, GWLP_WNDPROC, ctypes.cast(callback, ctypes.c_void_p))
        shell32.DragAcceptFiles(hwnd, True)
        return True
    except Exception:
        return False


# ---------- 文字起こし(裏で動かす) ----------

def worker(files: list[Path], q: queue.Queue, stop: threading.Event) -> None:
    """文字起こしをして、進み具合を q に送る。画面には直接さわらない。"""
    try:
        from faster_whisper import WhisperModel, decode_audio
    except Exception:
        q.put(("error", "文字起こしのソフト(faster-whisper)が見つかりません。\n"
                        "「Whisper文字起こしVer1.1」をダブルクリックして開き直してください(足りないものを自動で入れます)。"))
        return
    model = None
    for idx, audio_path in enumerate(files, 1):
        if stop.is_set():
            break
        try:
            q.put(("log", f"\n■ {idx}/{len(files)}  {audio_path.name}"))
            q.put(("status", "録音を読み込んでいます…"))
            audio = decode_audio(str(audio_path), sampling_rate=SR)
            q.put(("audio", audio))
            if model is None:
                q.put(("status", "音声認識モデルを読み込んでいます(初回は約3GBのダウンロードが入ります)…"))
                model = WhisperModel(MODEL_NAME, device="cpu", compute_type="int8",
                                     cpu_threads=os.cpu_count() or 4)
            out_path = unused_path(audio_path.with_name(audio_path.stem + "_文字起こし.txt"))
            q.put(("log", f"保存先: {out_path}"))
            q.put(("status", "文字起こし中…(録音の長さの約3倍かかります)"))
            start = time.time()
            segments, info = model.transcribe(
                audio, language="ja", beam_size=5, vad_filter=True,
                initial_prompt=INITIAL_PROMPT,
                condition_on_previous_text=False,   # 同じ文の繰り返し(重複)を防ぐ
                no_repeat_ngram_size=0,
            )
            total = info.duration or (audio.size / SR)
            with open(out_path, "x", encoding="utf-8") as f:
                for seg in segments:
                    line = f"[{fmt(seg.start)} - {fmt(seg.end)}] {seg.text.strip()}"
                    f.write(line + "\n")
                    f.flush()
                    q.put(("seg", seg.start, seg.end, total, time.time() - start, line))
                    if stop.is_set():
                        q.put(("log", "(途中で止めました。ここまでの分は保存されています)"))
                        break
            q.put(("done_file", out_path, time.time() - start))
        except Exception:
            q.put(("fail_file", audio_path, traceback.format_exc()))
    q.put(("finished",))


# ---------- 画面 ----------

class RoundButton(tk.Canvas):
    """四つ角の丸いボタン。config(state="normal"/"disabled") で押せる・押せないを切りかえる。"""

    def __init__(self, parent, text, command, color, color_dark, fg=WHITE, width=150, height=40, outline=None):
        super().__init__(parent, width=width, height=height, bg=parent["bg"],
                         highlightthickness=0, cursor="hand2")
        self.text, self.command = text, command
        self.color, self.color_dark, self.fg = color, color_dark, fg
        self.outline = outline          # 枠線の色(白地に色の枠線のボタンにするとき)
        self.w, self.h = width, height
        self.state = "normal"
        self.hover = False
        self.bind("<Enter>", lambda e: self._set_hover(True))
        self.bind("<Leave>", lambda e: self._set_hover(False))
        self.bind("<ButtonRelease-1>", self._click)
        self._draw()

    def _round_rect(self, x0, y0, x1, y1, r, **kw):
        pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1,
               x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
        return self.create_polygon(pts, smooth=True, **kw)

    def _draw(self):
        self.delete("all")
        line, width = "", 0
        if self.state == "disabled":
            fill, fg = OFF_FILL, OFF_TEXT     # 押せないとき:うすい灰色の地に、灰色の文字
        else:
            fill, fg = (self.color_dark if self.hover else self.color), self.fg
            if self.outline:
                line, width = self.outline, 2
        r = min(14, self.h / 2 - 2)
        self._round_rect(2, 2, self.w - 2, self.h - 2, r, fill=fill, outline=line, width=width)
        self.create_text(self.w / 2, self.h / 2, text=self.text, fill=fg,
                         font=("Yu Gothic UI", 11, "bold"))

    def set_text(self, text):
        self.text = text
        self._draw()

    def _set_hover(self, on):
        self.hover = on
        self._draw()

    def _click(self, _event):
        if self.state != "disabled" and self.command:
            self.command()

    def config(self, **kw):           # ttk.Button と同じ書き方で状態を変えられるようにする
        if "state" in kw:
            self.state = kw.pop("state")
            self.configure(cursor="arrow" if self.state == "disabled" else "hand2")
            self._draw()
        if kw:
            super().config(**kw)


class App:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        root.title(f"Whisper文字起こし{APP_VERSION}")
        root.report_callback_exception = self.show_error   # 思わぬエラーを画面に出す(黒い画面がないため)
        root.resizable(True, True)          # 右上の□で最大化できる
        root.minsize(880, 720)
        root.configure(bg=WHITE)
        root.option_add("*Font", "{Yu Gothic UI} 11")

        self.files: list[Path] = []
        self.dropped: list[list[str]] = []   # 画面に落とされたファイル名の箱
        self.outputs: list[Path] = []
        self.failed = 0
        self.q: queue.Queue = queue.Queue()
        self.stop = threading.Event()
        self.running = False
        self.audio = np.zeros(0, dtype=np.float32)
        self.env = np.zeros(WAVE_W)
        self.ww, self.wh = WAVE_W, WAVE_H      # 波形の今の大きさ(画面の大きさに合わせて変わる)
        self.sw, self.sh = SPEC_W, SPEC_H      # 音の動きの今の大きさ
        self.pw = WAVE_W                       # 進み具合の帯の今の長さ
        self.seg = (0.0, 0.0)          # いま表示している区間(秒)
        self.scan = 0.0                # 音の動きで見ている位置(秒)
        self.done_until = 0.0          # 処理が済んだところ(秒)
        self.progress = 0.0            # 0〜100
        self.bars = np.zeros(N_BARS)

        pad = {"padx": 14, "pady": 4}

        def label(text, size=11, color=TEXT, bold=False):
            return tk.Label(root, text=text, bg=WHITE, fg=color,
                            font=("Yu Gothic UI", size, "bold" if bold else "normal"))

        top = tk.Frame(root, bg=WHITE)
        top.pack(fill="x", padx=14, pady=(14, 6))
        self.btn_pick = RoundButton(top, "① 録音を選ぶ", self.pick, BLUE, BLUE_D)
        self.btn_run = RoundButton(top, "② 文字起こし開始", self.run, RED, RED_D, width=170)
        self.btn_strip = RoundButton(top, "③ 時刻を消す", self.strip, YELLOW, YELLOW_D, fg=TEXT)
        self.btn_stop = RoundButton(top, "止める", self.ask_stop, WHITE, LIGHT_BLUE, fg=BLUE, width=90, outline=BLUE)
        self.btn_open = RoundButton(top, "保存先を開く", self.open_folder, WHITE, LIGHT_BLUE, fg=BLUE, width=130, outline=BLUE)
        for b in (self.btn_pick, self.btn_run, self.btn_strip, self.btn_stop, self.btn_open):
            b.pack(side="left", padx=(0, 10))
        self.btn_run.config(state="disabled")
        self.btn_stop.config(state="disabled")
        self.btn_open.config(state="disabled")

        self.lbl_files = label("録音がまだ選ばれていません(この画面に録音をドラッグしても選べます)", color=SUB)
        self.lbl_files.pack(anchor="w", **pad)

        wrow = tk.Frame(root, bg=WHITE)
        wrow.pack(fill="x", padx=14)
        tk.Label(wrow, text="録音の波形(青=処理が済んだところ、赤い線=いま処理している場所)",
                 bg=WHITE, fg=SUB, font=("Yu Gothic UI", 10)).pack(side="left")
        self.btn_wave = RoundButton(wrow, "隠す", self.toggle_wave, WHITE, LIGHT_BLUE, fg=BLUE, width=80, height=28, outline=BLUE)
        self.btn_wave.pack(side="right")
        self.wave_box = tk.Frame(root, bg=WHITE)
        self.wave_box.pack(fill="x")
        self.wave_visible = True
        self.wave = tk.Canvas(self.wave_box, width=WAVE_W, height=WAVE_H, bg=PANEL, highlightthickness=0)
        self.wave.pack(fill="x", **pad)
        self.wave.bind("<Configure>", self.on_wave_resize)
        row = tk.Frame(root, bg=WHITE)
        row.pack(fill="x", padx=14)
        tk.Label(row, text="音の動き(スペクトラムアナライザー):波が動いていれば、音の入ったところを処理しています",
                 bg=WHITE, fg=SUB, font=("Yu Gothic UI", 10)).pack(side="left")
        self.btn_toggle = RoundButton(row, "隠す", self.toggle_spec, WHITE, LIGHT_BLUE, fg=BLUE, width=80, height=28, outline=BLUE)
        self.btn_toggle.pack(side="right")
        self.spec_box = tk.Frame(root, bg=WHITE)
        self.spec_box.pack(fill="both", expand=True)
        self.spec = tk.Canvas(self.spec_box, width=SPEC_W, height=SPEC_H, bg=PANEL, highlightthickness=0)
        self.spec.pack(fill="both", expand=True, **pad)
        self.spec.bind("<Configure>", self.on_spec_resize)
        legend = tk.Frame(self.spec_box, bg=WHITE)
        legend.pack(anchor="w", padx=14)
        for color, text in ((BLUE, "低い音域(300Hz未満)"), (YELLOW, "言葉の聞き分けに使われる音域(300〜3400Hz)"),
                            (RED, "高い音域(3400Hz超)")):
            tk.Label(legend, text="■", fg=color, bg=WHITE, font=("Yu Gothic UI", 12)).pack(side="left")
            tk.Label(legend, text=text + "   ", fg=SUB, bg=WHITE, font=("Yu Gothic UI", 10)).pack(side="left")
        tk.Label(self.spec_box, text="波の高さ=その高さの音の強さ。単位はdB(デシベル)で、録音できる一番大きな音を0dBとした目安です(正確な音量計ではありません)",
                 fg=SUB, bg=WHITE, font=("Yu Gothic UI", 10)).pack(anchor="w", padx=14)
        self.lbl_rate = tk.Label(self.spec_box, text="話す速さ:文字起こしが始まると表示します", bg=WHITE, fg=SUB,
                                 font=("Yu Gothic UI", 10))
        self.lbl_rate.pack(anchor="w", padx=14, pady=(2, 0))
        self.rates: list[float] = []
        self.spec_visible = True

        self.pbar = tk.Canvas(root, width=WAVE_W, height=14, bg=WHITE, highlightthickness=0)
        self.pbar.pack(fill="x", padx=14, pady=(8, 2))
        self.pbar.bind("<Configure>", self.on_pbar_resize)
        self.lbl_status = label("① 録音を選んでください", 11, TEXT, bold=True)
        self.lbl_status.pack(anchor="w", **pad)
        self.log = ScrolledText(root, width=90, height=11, font=("Yu Gothic UI", 10),
                                bg=WHITE, fg=TEXT, relief="solid", bd=1)
        self.log.pack(fill="both", expand=True, padx=14, pady=(0, 14))

        self.draw_wave()
        self.draw_progress()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(50, self.tick)

    # --- ボタン ---
    def toggle_wave(self) -> None:
        """録音の波形を、隠す/表示する。"""
        if self.wave_visible:
            self.wave_box.pack_forget()
            self.btn_wave.set_text("表示する")
        else:
            self.wave_box.pack(fill="x", after=self.btn_wave.master)
            self.btn_wave.set_text("隠す")
        self.wave_visible = not self.wave_visible

    def show_error(self, exc, val, tb) -> None:
        """画面の操作中に起きたエラーを、小さな窓で知らせる。"""
        detail = "".join(traceback.format_exception(exc, val, tb))
        if hasattr(self, "log"):
            self.write("エラー:\n" + detail)
        messagebox.showerror("うまくいきませんでした",
                             "この画面を撮影して、職場の情報システム担当に相談してください。\n\n" + detail[-800:])

    def update_env(self) -> None:
        self.env = envelope(self.audio, max(1, self.ww))
        peak = self.env.max() or 1.0
        self.env = self.env / peak

    def on_wave_resize(self, e) -> None:
        self.ww, self.wh = e.width, e.height
        self.update_env()
        self.draw_wave()

    def on_spec_resize(self, e) -> None:
        self.sw, self.sh = e.width, e.height

    def on_pbar_resize(self, e) -> None:
        self.pw = e.width
        self.draw_progress()

    def toggle_spec(self) -> None:
        """音の動きを、隠す/表示する。"""
        if self.spec_visible:
            self.spec_box.pack_forget()
            self.btn_toggle.set_text("表示する")
        else:
            self.spec_box.pack(fill="both", expand=True, after=self.btn_toggle.master)
            self.btn_toggle.set_text("隠す")
        self.spec_visible = not self.spec_visible

    def pick(self) -> None:
        names = filedialog.askopenfilenames(title="文字起こしする録音を選ぶ(複数選べます)",
                                            filetypes=AUDIO_TYPES)
        if names:
            self.set_files([Path(n) for n in names])

    def on_drop(self, names: list[str]) -> None:
        """画面にファイルが落とされたとき。txt は時刻を消す、それ以外は録音として選ぶ。"""
        if self.running:
            messagebox.showinfo("文字起こし中です", "いまは文字起こし中なので、終わってから落としてください。")
            return
        paths = [Path(n) for n in names if Path(n).is_file()]
        txts = [p for p in paths if p.suffix.lower() == ".txt"]
        audios = [p for p in paths if p.suffix.lower() != ".txt"]
        if txts and not audios:
            self.strip(txts)
        elif audios:
            self.set_files(audios)

    def set_files(self, files: list[Path]) -> None:
        self.files = files
        others = [p.name for p in files if p.suffix.lower() not in AUDIO_EXTS]
        if others:
            self.write("注意:録音として見慣れない形式のファイルがあります(読めないときは×になります):"
                       + "、".join(others))
        shown = "、".join(p.name for p in self.files[:3]) + ("…" if len(self.files) > 3 else "")
        self.lbl_files.config(text=f"選んだ録音:{len(self.files)}件  {shown}", fg=TEXT)
        self.btn_run.config(state="normal")
        self.lbl_status.config(text="波形を表示しています…(音が入っているか確かめられます)")
        threading.Thread(target=self.preview, args=(self.files[0],), daemon=True).start()

    def preview(self, path: Path) -> None:
        try:
            from faster_whisper import decode_audio
            self.q.put(("audio", decode_audio(str(path), sampling_rate=SR)))
            self.q.put(("status", "② 文字起こし開始 を押してください"))
        except Exception:
            self.q.put(("status", "波形を表示できませんでした(録音が読めないか、「Whisper文字起こしVer1.1」から開き直す必要があります)"))

    def run(self) -> None:
        self.running = True
        self.stop.clear()
        self.outputs, self.failed = [], 0
        for b in (self.btn_pick, self.btn_run, self.btn_strip):
            b.config(state="disabled")
        self.btn_stop.config(state="normal")
        self.progress = 0.0
        self.draw_progress()
        keep_awake(True)
        threading.Thread(target=worker, args=(list(self.files), self.q, self.stop), daemon=True).start()

    def ask_stop(self) -> None:
        if messagebox.askyesno("確認", "文字起こしを止めますか?\n(ここまでの分は保存されます)"):
            self.stop.set()
            self.lbl_status.config(text="止めています…(いま処理中の文が終わるまで少し待ちます)")

    def strip(self, given: list[Path] | None = None) -> None:
        names = given or filedialog.askopenfilenames(title="時刻を消すテキストを選ぶ(〜_文字起こし.txt)",
                                                     filetypes=[("テキスト", "*.txt")])
        made = []
        for n in names:
            try:
                made.append(strip_timestamps(Path(n)))
            except Exception:
                messagebox.showerror("うまくいきませんでした", f"{Path(n).name}\n\n{traceback.format_exc()}")
        if made:
            self.outputs = made
            self.btn_open.config(state="normal")
            messagebox.showinfo("終わりました", "時刻を消したテキストを作りました。\n" +
                                "\n".join(p.name for p in made) + "\n\n元のファイルも残っています。")

    def open_folder(self) -> None:
        if self.outputs:
            subprocess.run(f'explorer /select,"{self.outputs[-1]}"')

    def on_close(self) -> None:
        if self.running and not messagebox.askyesno(
                "確認", "文字起こしの途中です。画面を閉じると止まります。閉じますか?\n(ここまでの分は保存されます)"):
            return
        keep_awake(False)
        self.root.destroy()

    # --- 裏の処理からの知らせを受け取り、絵を動かす(0.05秒ごと) ---
    def tick(self) -> None:
        while self.dropped:                   # 画面に落とされたファイル
            self.on_drop(self.dropped.pop(0))
        try:
            while True:
                self.handle(self.q.get_nowait())
        except queue.Empty:
            pass
        self.animate()
        self.root.after(50, self.tick)

    def handle(self, msg: tuple) -> None:
        kind = msg[0]
        if kind == "status":
            self.lbl_status.config(text=msg[1])
        elif kind == "log":
            self.write(msg[1])
        elif kind == "audio":
            self.audio = msg[1]
            self.update_env()
            self.seg, self.scan, self.done_until = (0.0, 0.0), 0.0, 0.0
            self.rates = []
            self.draw_wave()
        elif kind == "seg":
            _, s, e, total, elapsed, line = msg
            self.seg, self.scan, self.done_until = (s, e), s, e
            self.progress = e / total * 100 if total else 0
            self.draw_progress()
            self.lbl_status.config(text=f"文字起こし中… {e / total * 100:5.1f}%  "
                                        f"いまの場所 {fmt(e)} / {fmt(total)}  経過 {fmt(elapsed)}")
            self.write(line)
            self.show_rate(s, e, line)
            self.draw_wave()
        elif kind == "done_file":
            self.outputs.append(msg[1])
            self.write(f"完了: {fmt(msg[2])} かかりました")
        elif kind == "fail_file":
            self.failed += 1
            self.write(f"×うまく文字起こしできませんでした: {msg[1].name}\n{msg[2]}")
        elif kind == "error":
            self.finish()
            messagebox.showerror("うまくいきませんでした", msg[1])
        elif kind == "finished":
            self.finish()
            if self.failed:
                messagebox.showerror("うまくいかなかった録音があります",
                                     "この画面を撮影して、職場の情報システム担当に相談してください。")
            elif self.outputs:
                messagebox.showinfo("終わりました", "文字起こしが終わりました。\n保存先:\n" +
                                    "\n".join(str(p) for p in self.outputs))

    def finish(self) -> None:
        self.running = False
        keep_awake(False)
        for b in (self.btn_pick, self.btn_strip):
            b.config(state="normal")
        self.btn_run.config(state="normal" if self.files else "disabled")
        self.btn_stop.config(state="disabled")
        self.btn_open.config(state="normal" if self.outputs else "disabled")
        self.lbl_status.config(text="終わりました" if not self.failed else "うまくいかなかった録音があります")

    def write(self, text: str) -> None:
        self.log.insert("end", text + "\n")
        self.log.see("end")

    # --- 絵 ---
    def draw_progress(self) -> None:
        c = self.pbar
        c.delete("all")
        c.create_rectangle(0, 3, self.pw, 11, fill=GRAY, outline="")
        x = self.pw * self.progress / 100
        if x > 0:
            c.create_rectangle(0, 3, x, 11, fill=BLUE, outline="")

    def draw_wave(self) -> None:
        c = self.wave
        c.delete("all")
        W, H = self.ww, self.wh
        mid = H / 2
        total = self.audio.size / SR if self.audio.size else 0
        done_x = int(self.done_until / total * W) if total else 0
        for x, v in enumerate(self.env):
            h = max(1, v * (H / 2 - 4))
            c.create_line(x, mid - h, x, mid + h, fill=BLUE if (total and x <= done_x and self.done_until) else WAVE_TODO)
        if total:
            c.create_line(done_x, 0, done_x, H, fill=RED, width=2)
        else:
            c.create_text(W / 2, mid, text="録音を選ぶと、ここに波形が出ます", fill=SUB)

    @staticmethod
    def bar_color(i: int) -> str:
        """色は音の高さで決める(低い音域=青、言葉の聞き分けに使われる音域=黄、高い音域=赤)。"""
        f = _CENTERS[i]
        return BLUE if f < VOICE_LO else (YELLOW if f <= VOICE_HI else RED)

    def show_rate(self, s: float, e: float, line: str) -> None:
        """この文の話す速さ(1分あたりの文字数)を、標準の毎分200文字とくらべて表示する。"""
        text = re.sub(r"[\s、。,.!?!?「」『』()()・…ー-]", "", TS_LINE.sub("", line))
        dur = e - s
        if dur < 0.8 or not text:
            return
        rate = len(text) / dur * 60                    # 毎分の文字数
        self.rates.append(rate)
        avg = float(np.mean(self.rates))
        if rate > STANDARD_RATE * 1.15:
            word = "→ 標準より速い"
        elif rate < STANDARD_RATE * 0.85:
            word = "→ 標準よりゆっくり"
        else:
            word = "→ ほぼ標準"
        self.lbl_rate.config(text=f"話す速さ(いま映している文):毎分{rate:.0f}文字  {word}"
                                  f"(標準は毎分{STANDARD_RATE}文字)   この録音の平均 毎分{avg:.0f}文字", fg=TEXT)

    def animate(self) -> None:
        if not self.spec_visible:
            return
        c = self.spec
        c.delete("all")
        if self.running and self.audio.size and self.seg[1] > self.seg[0]:
            # 最後に文字になった区間を、話している速さのまま(実際の速さで)くり返しなぞって表示する
            self.scan += 0.05
            if self.scan >= self.seg[1]:
                self.scan = self.seg[0]
            new = spectrum(self.audio, int(self.scan * SR), frames=1)   # 約0.13秒ずつ見る
            new = np.convolve(new, [0.25, 0.5, 0.25], mode="same")        # となりの棒となじませて、ちらつきを抑える
        else:
            new = np.zeros(N_BARS)
        # 声が出たらすぐ上がり、止まったら少しゆっくり下がる(話す区切りが見える)
        rate = np.where(new > self.bars, 0.6, 0.25)
        self.bars += (new - self.bars) * rate
        W, H = self.sw, self.sh
        # 96の周波数帯の値を、横1画素ごとにつないで、すき間のない1つの波として描く
        centers = (np.arange(N_BARS) + 0.5) * W / N_BARS
        xs = np.arange(0, W + 1, dtype=float)
        ys = H - np.maximum(2, np.interp(xs, centers, self.bars) * (H - 10))
        for color, (i0, i1) in ((BLUE, BAND_BLUE), (YELLOW, BAND_YELLOW), (RED, BAND_RED)):
            x0, x1 = int(i0 * W / N_BARS), int(i1 * W / N_BARS)
            seg = np.column_stack([xs[x0:x1 + 1], ys[x0:x1 + 1]]).ravel().tolist()
            if len(seg) >= 4:
                c.create_polygon([x0, H] + seg + [x1, H], fill=color, outline=color)
        # 目盛り(dB)。録音できる一番大きな音を0dBとした目安
        for db in (-20, -40, -60):
            y = H - (db + 80) / 65 * (H - 10)
            c.create_line(0, y, W, y, fill=GRID, dash=(2, 4))
            c.create_text(4, y - 2, text=f"{db}dB", anchor="sw", fill=SUB, font=("Yu Gothic UI", 8))
        if not self.running:
            c.create_text(W / 2, H / 2, text="文字起こし中に動きます", fill=SUB)


def main() -> None:
    if sys.stderr:                        # PowerShell から開いたときは、落ちた原因を表示する
        faulthandler.enable()
    root = tk.Tk()
    app = App(root)
    enable_drop(root, app.dropped.append)   # 落とされたファイル名は箱に入れ、tick() で取り出す
    if len(sys.argv) > 1:                 # 「Whisper文字起こしVer1.1」のアイコンに録音を落として開いたとき
        root.after(200, app.on_drop, sys.argv[1:])
    root.mainloop()


if __name__ == "__main__":
    main()
