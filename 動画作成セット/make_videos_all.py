# -*- coding: utf-8 -*-
"""
複数のpptxを、まとめて音声付き動画(mp4)にし、番号を付けて保存するスクリプト。
1本ずつの処理は make_narrated_video.py(同じフォルダ)の仕組みをそのまま使う。

このセットはMITライセンスで提供しています。
Copyright (c) 2026 i-hinto(くわしくはLICENSE)

番号の付け方(ファイル名で判断):
  1. 名前の先頭に番号があれば(例:「01_…」「02_…」)、その番号をそのまま使う。
  2. 番号がなければ、前の決まりで判断する
     (「はじめに」→ 01、「導入手順」→ 02、「操作手順書」→ 03)。
  3. どちらにも当たらないもの、または番号が重なったものは、
     その後ろの空いている番号を名前順で付ける。
出力:最初のpptxと同じフォルダの「音声付き動画」フォルダに
  「01_はじめに…_音声付き.mp4」のような名前で保存する(元の先頭の番号は付け替える)。
進行状況は画面に表示する(ログファイルは作らない)。

使い方: python make_videos_all.py "pptx1" "pptx2" "pptx3"
"""
import re
import sys
import tempfile
from pathlib import Path

import av
import make_narrated_video as mnv

ORDER = [("はじめに", 1), ("導入手順", 2), ("操作手順書", 3)]


def number_for(path):
    m = re.match(r"^(\d+)_", path.stem)          # 先頭の番号を優先する
    if m:
        return int(m.group(1))
    for key, no in ORDER:
        if key in path.stem:
            return no
    return None


def make_one(src, out_mp4):
    work = out_mp4.with_name(out_mp4.stem + "_作成中.mp4")
    for old in (out_mp4, work):
        if old.exists():
            old.unlink()
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        items = mnv.export_slides_and_speech(src, tmp)
        try:
            mnv.build_mp4(items, work, tmp)
        except Exception:
            if work.exists():
                work.unlink()
            raise
    with av.open(str(work)) as chk:
        kinds = {s.type for s in chk.streams}
        dur = (chk.duration or 0) / 1_000_000
    if "video" not in kinds or "audio" not in kinds or dur < 1:
        work.unlink()
        raise RuntimeError(f"動画の確認で問題が見つかりました: {src.name}")
    work.rename(out_mp4)
    return dur


def main():
    files = [Path(a).resolve() for a in sys.argv[1:]]
    files = [f for f in files if f.suffix.lower() == ".pptx" and f.exists()]
    if not files:
        print("pptxファイルを、このファイルのアイコンの上にまとめて落としてください。")
        sys.exit(1)

    known = sorted([f for f in files if number_for(f)], key=lambda f: (number_for(f), f.name))
    others = sorted([f for f in files if not number_for(f)], key=lambda f: f.name)
    plan, used = [], set()
    for f in known:
        no = number_for(f)
        if no in used:                  # 同じ番号が2つあれば、あとのものは後ろに回す
            others.append(f)
            continue
        used.add(no)
        plan.append((no, f))
    nxt = max(used, default=0) + 1
    for f in others:
        plan.append((nxt, f))
        nxt += 1

    out_dir = files[0].parent / "音声付き動画"
    out_dir.mkdir(exist_ok=True)
    print("次の順番で動画を作ります:")
    for no, f in plan:
        print(f"  {no:02d} ← {f.name}")

    done = []
    for no, f in plan:
        base = re.sub(r"^\d+_", "", f.stem)
        out = out_dir / f"{no:02d}_{base}_音声付き.mp4"
        print(f"\n[{no:02d}] {f.name} を動画にしています…")
        dur = make_one(f, out)
        print(f"  できました(約{dur / 60:.1f}分): {out.name}")
        done.append(out)

    print(f"\nすべて終わりました。保存先: {out_dir}")
    try:
        import os
        os.startfile(str(out_dir))
    except Exception:
        pass


if __name__ == "__main__":
    main()
