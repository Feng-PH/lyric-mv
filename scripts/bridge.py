"""把歌词分镜台工程、cel-lyric-mv 分镜或 wink 时间线导出到新目录。

与 wink 的 timeline.py 放在同一目录。镜头按成片相对时间排列，音源偏移
仅作元信息。不会将歌词分隔符推断为重音时刻，也不会生成逐字时间。
"""
import argparse
import csv
from decimal import Decimal
from fractions import Fraction
from io import StringIO
import json
from pathlib import Path

from timeline import ae, number, prepare, safe_cell


HEADER = ["起帧", "止帧(不含)", "帧数", "入秒", "出秒", "标记",
          "声音", "素材景别", "排字", "动作", "接点"]
METHODS = {"wink": "字入镜", "moxia": "叠境排版", "xzz": "定格手书",
           "guangying": "剪映叠轨", "none": ""}


def as_json(value):
    """保留精确切点。不能无损往返的秒数写成 wink 接受的分数字符串。"""
    q = Fraction(value)
    if q.denominator == 1:
        return q.numerator
    n = float(q)
    return n if number(n) == q else str(q)


def positive_ms(value, field, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{field} 应为不小于 {minimum} 的整数毫秒")
    return value


def studio(data):
    offset = positive_ms(data.get("offset", 0), "offset")
    cues, elapsed = [], 0
    for i, line in enumerate(data["lines"], 1):
        raw, n = line["raw"], line["n"]
        if not isinstance(raw, str) or type(n) is not int or n < 1:
            raise ValueError(f"第 {i} 镜缺少歌词文字或画面编号")
        text = raw.replace("｜", "|").replace("|", "").strip()
        method, note = line.get("method", "none"), line.get("note", "")
        if method not in METHODS or not isinstance(note, str):
            raise ValueError(f"第 {i} 镜的手法或备注格式不正确")
        layout = [raw.strip() if text else "无字"]
        if "x" in line and "y" in line:
            layout.append(f"位置 {line['x']}%,{line['y']}%")
        if "size" in line:
            layout.append(f"字号 {line['size']}%")
        if "color" in line:
            layout.append(str(line["color"]))
        cues.append({
            "t": Fraction(elapsed, 1000), "label": f"{i:02} {text or '空镜'}",
            "sound": text, "visual": f"画面 #{n}", "type": " · ".join(layout),
            "motion": METHODS[method], "join": note,
            "method": method, "note": note, "n": n,
        })
        elapsed += positive_ms(line["d"], f"第 {i} 镜 d", 1)
    return {"source": "08", "name": data.get("name", ""),
            "offset": offset, "source_offset_ms": offset,
            "duration": Fraction(elapsed, 1000), "cues": cues}


def cel(data):
    start, end = number(data["start"]), number(data["end"])
    intro = number(data.get("intro", 0))
    pre = number(data.get("pre", intro))
    if not (0 <= start < end and 0 <= pre <= min(start, intro)):
        raise ValueError("请检查 story.json 的 start、end、intro 和 pre")
    duration = end - start + intro
    # 与 cel 的 prepare_audio.py 一致，原曲 start 秒对齐成片 intro 秒。
    # 实际读取音频从 start-pre 秒起，成片 intro-pre 秒之前没有这段原曲。
    shots = data["shots"]
    times = [number(s["at"]) for s in shots] + [duration]
    lyrics = []
    for line in data.get("lines", []):
        if line.get("title"):
            continue
        a = number(line["on"][0] if line.get("on") else line["at"])
        b = number(line["off"])
        if not 0 <= a < b <= duration + Fraction(1, 10000):
            raise ValueError("歌词区间超出成片，请检查 on、at、off")
        lyrics.append((a, b, line["text"]))
    lyrics.sort(key=lambda item: item[0])

    cues = []
    for i, shot in enumerate(shots):
        t, stop = times[i:i+2]
        # 保留跨镜歌词的关联，不把歌词起唱时间改成换镜时间。
        sound = " / ".join(text for a, b, text in lyrics if a < stop and b > t)
        meaning = shot.get("meaning") or "分镜"
        motion = shot.get("motion", "")
        if not motion and "zoom" in shot:
            motion = "缩放 " + " → ".join(map(str, shot["zoom"]))
        join = shot.get("join", "")
        if not join and shot.get("blend"):
            join = f"入镜混合 {shot['blend']} 秒"
        cues.append({
            "t": t, "label": f"{i+1:02} {meaning}",
            "sound": sound, "visual": shot.get("frame", ""),
            "type": shot.get("type", ""), "motion": motion, "join": join,
        })
    return {"source": "cel-lyric-mv", "duration": duration,
            "source_start": start, "source_end": end, "intro": intro, "pre": pre,
            "source_in_sec": start - pre, "timeline_in_sec": intro - pre,
            "cues": cues}


def convert(data, fps=None):
    if not isinstance(data, dict):
        raise ValueError("输入必须是 JSON 对象")
    if "cues" in data:
        result = dict(data)
    elif "shots" in data and {"start", "end"} <= data.keys():
        result = cel(data)
    elif "lines" in data and isinstance(data["lines"], list):
        result = studio(data)
    else:
        raise ValueError("请选择 08 工程、cel 的 story.json 或 wink 的 cues.json")
    result["fps"] = fps if fps is not None else data.get("fps", 60)
    return result


def export(src, dest, fps, jsx):
    data = json.loads(src.read_text(encoding="utf-8-sig"), parse_float=Decimal,
                      parse_constant=Decimal)
    timeline = convert(data, fps)
    rate, rows = prepare(timeline)
    table = StringIO(newline="")
    writer = csv.writer(table)
    writer.writerow(HEADER)
    writer.writerows([safe_cell(v) for v in row] for row in rows)
    payload = json.dumps(timeline, ensure_ascii=False, indent=2,
                         default=as_json, allow_nan=False) + "\n"
    files = {"cues.json": payload.encode("utf-8"), "cuts.csv": table.getvalue().encode("utf-8-sig")}
    if jsx:
        files["cues.jsx"] = ae(rate, rows).encode("utf-8")

    # 输入、帧区间、编码全部通过后才创建目录，禁止复用已存在的空目录。
    dest.mkdir(parents=True, exist_ok=False)
    for name, content in files.items():
        with (dest / name).open("xb") as stream:
            stream.write(content)
    print(f"{len(rows)} cues / {rows[-1][1]} frames @ {rate} fps")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="08 工程、story.json 或 cues.json")
    parser.add_argument("newdir", type=Path, help="尚未创建的输出目录")
    parser.add_argument("--fps", type=int, choices=(30, 60), help="覆盖输入帧率，输入无帧率时默认 60")
    parser.add_argument("--jsx", action="store_true", help="另存 AE 空对象图层标记脚本")
    args = parser.parse_args()
    try:
        export(args.input, args.newdir, args.fps, args.jsx)
    except FileExistsError:
        parser.error("目标已存在，请使用新目录")
    except KeyError as exc:
        parser.error(f"缺少字段 {exc}")
    except (ValueError, TypeError, OSError, AttributeError, IndexError, ArithmeticError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
