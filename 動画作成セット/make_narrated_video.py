# -*- coding: utf-8 -*-
"""
音声付き動画を作るスクリプト(v4)。

このセットはMITライセンスで提供しています。
Copyright (c) 2026 i-hinto(くわしくはLICENSE)

PowerPointの「ビデオの作成」は使わない(再生時のちらつきの原因になるため)。
  1. PowerPointで各スライドを画像(1280x720)として書き出し、ノート欄の台本を読む
  2. Windows標準の日本語音声で台本を読み上げ、スライドごとの音声を作る
  3. 画像と音声を組み合わせ、再生ソフトで乱れにくい設定のMP4にする
     (30フレーム/秒・一定、Bフレームなし、1秒ごとにキーフレーム)

すべてパソコンの中で処理する(初回の部品の取得を除き、インターネットには接続しない)。
必要なもの: Windows、PowerPoint、Python、pywin32・av・numpy(.batが自動で入れる)

使い方: python make_narrated_video.py "pptxのパス"
出力: pptxと同じフォルダに「元のファイル名_音声付き.mp4」。元のpptxは変更しない。
一時ファイル(画像・音声)は処理後に自動で削除する。進行状況は画面に表示する。
"""
import os
import sys
import tempfile
import wave
from fractions import Fraction
from pathlib import Path

import av
import numpy as np
import win32com.client

W, H, FPS = 1280, 720, 30
GAP = 1.0             # 読み上げ後、次のスライドへ進むまでの秒数
EMPTY_NOTE_SEC = 5.0  # ノートが空のスライドを表示する秒数
SPEECH_RATE = 0       # 読み上げの速さ(-10〜10、0が標準)
SSFM_CREATE_FOR_WRITE = 3
SAFT48K16BIT_MONO = 38
AUDIO_RATE = 48000


def pick_japanese_voice(voice):
    for token in voice.GetVoices():
        desc = token.GetDescription()
        if any(k in desc for k in ("Japanese", "日本語", "Haruka", "Ayumi", "Ichiro", "Sayaka")):
            voice.Voice = token
            return desc
    return None


def notes_text(slide):
    try:
        for shp in slide.NotesPage.Shapes:
            if shp.PlaceholderFormat.Type == 2 and shp.HasTextFrame:  # ノートの本文
                return shp.TextFrame.TextRange.Text.strip()
    except Exception:
        pass
    return ""


def export_slides_and_speech(src, tmp):
    """スライド画像と読み上げ音声を作る。[(画像パス, 音声パス or None), ...] を返す。"""
    voice = win32com.client.Dispatch("SAPI.SpVoice")
    desc = pick_japanese_voice(voice)
    if not desc:
        print("日本語の音声が見つかりません。Windowsの設定で日本語の音声を追加してください。")
        sys.exit(1)
    voice.Rate = SPEECH_RATE
    print(f"使用する音声: {desc}")

    app = win32com.client.Dispatch("PowerPoint.Application")
    pres = app.Presentations.Open(str(src), True, False, False)  # 読み取り専用・ウィンドウなし
    items = []
    try:
        n = pres.Slides.Count
        for i in range(1, n + 1):
            slide = pres.Slides(i)
            img = tmp / f"slide{i:02d}.png"
            slide.Export(str(img), "PNG", W, H)
            text = notes_text(slide)
            wav = None
            if text:
                wav = tmp / f"slide{i:02d}.wav"
                stream = win32com.client.Dispatch("SAPI.SpFileStream")
                stream.Format.Type = SAFT48K16BIT_MONO
                stream.Open(str(wav), SSFM_CREATE_FOR_WRITE, False)
                voice.AudioOutputStream = stream
                voice.Speak(text)
                stream.Close()
            items.append((img, wav))
            print(f"  {i}/{n}: 画像と音声を用意しました")
    finally:
        pres.Close()
    return items


def read_wav(path):
    with wave.open(str(path), "rb") as w:
        rate = w.getframerate()
        ch = w.getnchannels()
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    if ch > 1:
        data = data.reshape(-1, ch).mean(axis=1).astype(np.int16)
    if rate != AUDIO_RATE:  # 念のため48kHzにそろえる(線形補間)
        x_old = np.linspace(0, 1, len(data), endpoint=False)
        x_new = np.linspace(0, 1, int(len(data) * AUDIO_RATE / rate), endpoint=False)
        data = np.interp(x_new, x_old, data).astype(np.int16)
    return data


def open_video_stream(container):
    for name, opts in (("libx264", {"crf": "20", "preset": "veryfast", "bf": "0", "g": "30"}),
                       ("h264_mf", {"bf": "0", "g": "60"}),
                       ("libopenh264", {"g": "60"}),
                       ("mpeg4", {"bf": "0", "g": "60", "q:v": "3"})):
        try:
            st = container.add_stream(name, rate=FPS)
        except Exception:
            continue
        st.width, st.height, st.pix_fmt = W, H, "yuv420p"
        st.options = opts
        if name != "libx264":
            st.bit_rate = 3_000_000
        try:
            st.codec_context.max_b_frames = 0
        except Exception:
            pass
        print(f"動画の形式: {name}")
        return st
    print("動画を作る部品が見つかりません。")
    sys.exit(1)


def build_mp4(items, out_mp4, tmp):
    # 1) 全スライドの音声を、映像のフレーム数に合わせた長さで1本のwavにつなぐ
    plan = []      # (画像パス, フレーム数, 秒)
    tracks = []
    for img, wav in items:
        if wav:
            samples = read_wav(wav)
            samples = np.concatenate([samples, np.zeros(int(GAP * AUDIO_RATE), dtype=np.int16)])
        else:
            samples = np.zeros(int(EMPTY_NOTE_SEC * AUDIO_RATE), dtype=np.int16)
        nframes = max(1, round(len(samples) / AUDIO_RATE * FPS))
        need = int(round(nframes / FPS * AUDIO_RATE))
        if len(samples) < need:
            samples = np.concatenate([samples, np.zeros(need - len(samples), dtype=np.int16)])
        tracks.append(samples[:need])
        plan.append((img, nframes, need / AUDIO_RATE))
    full_wav = tmp / "narration_all.wav"
    with wave.open(str(full_wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(AUDIO_RATE)
        w.writeframes(np.concatenate(tracks).astype(np.int16).tobytes())

    container = av.open(str(out_mp4), mode="w")
    vst = open_video_stream(container)
    ast = container.add_stream("aac", rate=AUDIO_RATE)

    # 2) 映像を書き込む(PyAV公式の例と同じ方式:毎フレーム新しく作り、時刻は自動で付ける)
    count = 0
    total = len(plan)
    for idx, (img, nframes, sec) in enumerate(plan, 1):
        with av.open(str(img)) as ic:
            src = next(ic.decode(video=0))
        arr = src.reformat(width=W, height=H, format="rgb24").to_ndarray()
        for _ in range(nframes):
            vf = av.VideoFrame.from_ndarray(arr, format="rgb24")
            for pkt in vst.encode(vf):
                container.mux(pkt)
            count += 1
        print(f"  映像 {idx}/{total}: {sec:.1f}秒")
    for pkt in vst.encode():
        container.mux(pkt)

    # 3) 音声を書き込む(wavを読み込んで、そのままAACに変換する一般的な方法)
    print("  音声を書き込んでいます…")
    with av.open(str(full_wav)) as ac:
        for af in ac.decode(audio=0):
            af.pts = None
            for pkt in ast.encode(af):
                container.mux(pkt)
    for pkt in ast.encode():
        container.mux(pkt)
    container.close()
    return count / FPS


def main():
    if len(sys.argv) < 2:
        print('使い方: python make_narrated_video.py "pptxのパス"')
        sys.exit(1)
    src = Path(sys.argv[1]).resolve()
    if not src.exists():
        print(f"ファイルが見つかりません: {src}")
        sys.exit(1)
    if src.suffix.lower() != ".pptx":
        print(f"pptxファイルではありません: {src.name}")
        print("音声を付けたいPowerPointのファイル(.pptx)を落としてください。")
        sys.exit(1)
    out_mp4 = src.with_name(src.stem + "_音声付き.mp4")
    work_mp4 = src.with_name(src.stem + "_作成中.mp4")
    for old in (out_mp4, work_mp4):  # 前回の失敗で残った壊れたファイルを消す
        if old.exists():
            old.unlink()
            print(f"前回の残りを削除しました: {old.name}")

    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        print("スライドの画像と読み上げ音声を作っています…")
        items = export_slides_and_speech(src, tmp)
        print("動画にまとめています…")
        try:
            length = build_mp4(items, work_mp4, tmp)
        except Exception:
            if work_mp4.exists():
                work_mp4.unlink()
            raise

    # できた動画を開き直して、映像と音声が入っているか確かめる
    with av.open(str(work_mp4)) as chk:
        kinds = sorted({s.type for s in chk.streams})
        dur = (chk.duration or 0) / 1_000_000
    if "video" not in kinds or "audio" not in kinds or dur < 1:
        work_mp4.unlink()
        print(f"動画の確認で問題が見つかりました(中身: {kinds}、長さ {dur:.0f}秒)。")
        sys.exit(1)
    work_mp4.rename(out_mp4)
    print(f"確認済み:映像と音声あり、長さ 約{dur / 60:.1f}分")
    print(f"動画を保存しました: {out_mp4}")
    try:
        os.startfile(str(out_mp4))  # 再生ソフトで自動的に開く
    except Exception:
        pass

if __name__ == "__main__":
    main()
