"""Convert absolute cue times to contiguous frame intervals and optional AE markers."""
import argparse
import csv
from fractions import Fraction
import json
from pathlib import Path


def number(x):
    if isinstance(x, bool):
        raise ValueError("时间及帧率需要是数字")
    return Fraction(str(x))


def prepare(data):
    fps, duration = number(data["fps"]), number(data["duration"])
    if not 0 < fps <= 240 or duration <= 0:
        raise ValueError("需要正时长及 0–240 之间的正帧率")
    cues = data["cues"]
    if not isinstance(cues, list) or not cues or number(cues[0]["t"]) != 0:
        raise ValueError("第一条必须从 0 秒开始")
    ticks = [number(c["t"]) for c in cues] + [duration]
    frames = [int(t * fps + Fraction(1, 2)) for t in ticks]
    if any(t < 0 for t in ticks) or any(a >= b for a, b in zip(frames, frames[1:])):
        raise ValueError("检查时间顺序、总时长或同帧冲突，请合并同帧动作")
    rows = []
    for i, cue in enumerate(cues):
        label = cue["label"]
        if not isinstance(label, str) or not label.strip():
            raise ValueError("标记名不能为空")
        a, b = frames[i:i+2]
        parts = [str(cue.get(k, "")) for k in ("label", "sound", "visual", "type", "motion", "join")]
        rows.append([a, b, b-a, f"{float(a/fps):.6f}", f"{float(b/fps):.6f}", *parts])
    return fps, rows


def ae(fps, rows):
    marks = json.dumps([[r[0], r[5]] for r in rows], ensure_ascii=True)
    return """(function () {
    var c = app.project && app.project.activeItem;
    if (!(c instanceof CompItem)) { alert("Open a composition first."); return; }
    var fps = %s, end = %d, marks = %s;
    if (Math.abs(c.frameRate - fps) > 0.0005 || c.duration / c.frameDuration + 0.001 < end) {
        alert("Check comp frame rate and duration."); return;
    }
    app.beginUndoGroup("Lyric MAD cues");
    try {
        var layer = c.layers.addNull(c.duration);
        layer.name = "Lyric MAD cues";
        layer.startTime = 0;
        layer.inPoint = 0;
        layer.outPoint = c.duration;
        for (var i = 0; i < marks.length; ++i) {
            layer.property("ADBE Marker").setValueAtTime(
                marks[i][0] * c.frameDuration, new MarkerValue(marks[i][1]));
        }
    } finally { app.endUndoGroup(); }
})();
""" % (float(fps), rows[-1][1], marks)


def safe_cell(v):
    if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + v
    return v


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("input", type=Path)
    p.add_argument("csv", type=Path)
    p.add_argument("--jsx", type=Path)
    args = p.parse_args()
    try:
        paths = [f.resolve() for f in (args.input, args.csv, args.jsx) if f]
        if len(paths) != len(set(paths)):
            raise ValueError("输入和输出路径需要各不相同")
        data = json.loads(args.input.read_text(encoding="utf-8-sig"), parse_float=str)
        fps, rows = prepare(data)
        if args.csv.exists() or (args.jsx and args.jsx.exists()):
            raise ValueError("输出文件已存在，请换用新文件名")
        with args.csv.open("x", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["起帧", "止帧(不含)", "帧数", "入秒", "出秒", "标记", "声音", "素材景别", "排字", "动作", "接点"])
            w.writerows([safe_cell(v) for v in row] for row in rows)
        if args.jsx:
            with args.jsx.open("x", encoding="utf-8") as f:
                f.write(ae(fps, rows))
        print(f"{len(rows)} cues / {rows[-1][1]} frames @ {fps} fps")
    except (KeyError, TypeError, ValueError, ZeroDivisionError, OSError, AttributeError) as e:
        p.error(str(e))


if __name__ == "__main__":
    main()
