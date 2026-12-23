"""Local project journal and disk-based recovery. Independent of chat history."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import os
import re
import shutil
import tempfile
import uuid

from _mvfiles import dump_json, load_json, fingerprint

INDEX = Path(os.environ.get("LYRIC_MV_HOME", Path.home()/".cache"/"lyric-mv"))/"projects"
STATE = "progress.json"
VERSIONS = re.compile(r"v[0-9]{3,}")
PLATE = re.compile(r"plates/[0-9]{3,}b?\.png")


def instant():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def path_in(root, rel):
    p = (root / rel).resolve()
    if not p.is_relative_to(root) or p == root:
        raise ValueError("工程内路径越界")
    return p


def state(root):
    data = load_json(root/STATE)
    if data.get("format") != "lyric-mv/1" or not re.fullmatch("[a-f0-9]{32}", data["id"]):
        raise ValueError("未找到匹配的歌词 MV 工程")
    return data


@contextmanager
def lock(root):
    """OS advisory lock. A stopped process cannot leave the project locked."""
    with (root/".session.lock").open("a+b") as h:
        try:
            if os.name == "nt":
                import msvcrt
                if h.tell() == 0:
                    h.write(b"1")
                    h.flush()
                h.seek(0)
                msvcrt.locking(h.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(h, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            raise ValueError("这个工程还有任务在运行，请等当前步骤结束。") from e
        yield


def atomic_copy(src, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as h:
        tmp = Path(h.name)
    try:
        shutil.copyfile(src, tmp)
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)


def archive(root, path):
    if path.exists():
        dst = path_in(root, "history/"+uuid.uuid4().hex[:12]+"/"+path.name)
        atomic_copy(path, dst)


def known(base, global_scope=False):
    roots = set(p.parent.resolve() for p in base.glob("*/"+STATE))
    try:
        entries = list(INDEX.glob("*.json")) if global_scope else []
    except OSError:
        entries = []
    for f in entries:
        try:
            root = Path(load_json(f)["root"]).resolve()
            if (root/STATE).is_file() and state(root)["id"] == f.stem:
                roots.add(root)
        except (OSError, KeyError, ValueError, TypeError):
            continue
    for p in sorted(roots):
        try:
            yield p, state(p)
        except (OSError, ValueError, KeyError, TypeError):
            continue


def select(base, key=None, global_scope=False):
    options = [(p,s) for p,s in known(base,global_scope)
               if (s["stage"] != "完成" if not key else s["key"] == key)]
    if not global_scope:
        options = [(p,s) for p,s in options if p.parent == base]
    active = [(p,s) for p,s in options if s["stage"] != "完成"]
    if active:
        options = active
    if len(options)>1:
        raise ValueError("有多个匹配的工程，需指定目录。\n" + "\n".join(str(p) for p,s in options))
    return options[0][0] if options else None


def create(base, song, refs, target, new=False):
    sources = [p.resolve(strict=True) for p in [song, *refs]]
    items = []
    for i,src in enumerate(sources):
        ext = src.suffix.lower()
        if not src.is_file() or not re.fullmatch(r"\.[a-z0-9]{1,10}", ext):
            raise ValueError("需要带扩展名的歌曲文件与参考图")
        name = ("song" if not i else f"ref{i:02}") + ext
        items.append(dict(path="sources/"+name, sha256=fingerprint(src)))
    key = digest([target, *[i["sha256"] for i in items]])
    if not new:
        existing = select(base,key)
        if existing:
            with lock(existing):
                old = state(existing)
                for src, entry in zip(sources,old["inputs"]):
                    dst = path_in(existing,entry["path"])
                    if not dst.exists() and fingerprint(src) == entry["sha256"]:
                        atomic_copy(src,dst)
            return existing
    title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", song.stem).strip(" .")[:48] or "歌曲"
    uid = uuid.uuid4().hex
    root = base/(title+"-"+uid[:8])
    root.mkdir(parents=True)
    (root/".gitignore").write_text("*\n","utf8")
    data = dict(format="lyric-mv/1",id=uid,key=key,created=instant(),title=title,target=target,
                inputs=items,accepted={},pending=[],notes=[],stage="导入素材",next="核实原始文件")
    with lock(root):
        save(root,data)
        for src,item in zip(sources,items):
            atomic_copy(src,path_in(root,item["path"]))
        data.update(stage="素材就绪",next="生成试听音轨")
        save(root,data)
    return root


def verify_sources(root,data):
    for item in data["inputs"]:
        f = path_in(root,item["path"])
        if not f.is_file() or fingerprint(f) != item["sha256"]:
            raise ValueError(f"素材缺失或变化，请补齐原文件 {item['path']}")


def save(root,data):
    data["updated"] = instant()
    dump_json(root/STATE,data)
    lines = ["# "+data["title"]+" · 歌词 MV", "",
             "当前阶段　"+data["stage"],"下一步　"+data["next"],
             "目标　"+data["target"],"本地输入　"+"、".join(x["path"] for x in data["inputs"]),
             "最近更新　"+data["updated"]]
    if data.get("range"):
        lines += [data["range"], "画风　"+data.get("style","")[:200]]
    if data.get("planned"):
        lines += ["镜头说明见 story.json，出图清单见 jobs.json，时间和排字见 plan.json。",
                  "已验收　"+("、".join(sorted(data["accepted"])) or "暂无"),
                  "待处理　"+("、".join(data["pending"]) or "无")]
    if data.get("version"):
        lines.append("最近通过技术检查的版本　"+data["version"]+"/MV.mp4")
    if data.get("error"):
        lines.append("上次中断　"+data["error"])
    if data.get("notes"):
        lines.extend(["## 最近的制作决定"]+["- "+x for x in data["notes"][-8:]])
    lines.append("续做时用总技能的 resume 命令核对磁盘。素材、长表和旧版留在本工程内。")
    tmp=root/".resume.tmp"
    tmp.write_text("\n\n".join(lines)+"\n","utf8")
    tmp.replace(root/"续做.md")
    # A sandbox may allow the current project but not the per-user index.
    # Checkpoints and local discovery must still work in that environment.
    try:
        INDEX.mkdir(parents=True,exist_ok=True)
        dump_json(INDEX/(data["id"]+".json"),{"root":str(root)})
    except OSError:
        pass


def job_signature(root, job):
    return digest([job, [fingerprint(path_in(root,p)) if path_in(root,p).is_file() else None
                         for p in job["refs"]]])


def image_jobs(root):
    jobs = load_json(root/"jobs.json")
    if not jobs or any(not PLATE.fullmatch(j["output"]) for j in jobs):
        raise ValueError("请重新生成出图清单")
    return {j["output"]:j for j in jobs}


def plan_signature(root):
    return digest([fingerprint(root/x) for x in ("story.json","jobs.json","plan.json")])


def reconcile(root,data):
    if not (root/"input.json").is_file() or not (root/"listen.wav").is_file():
        data.update(stage="待定位",next="运行 ingest 补齐试听音轨与输入信息")
        return
    if not (root/"story.json").is_file():
        data.update(stage="听歌定位",next="听原声，核实段落并写 story.json")
        return
    if (not all((root/f).is_file() for f in ("jobs.json","plan.json")) or
            data.get("planned") != plan_signature(root)):
        data.update(stage="待规划",next="核对 story.json，运行 plan")
        return
    accepted = data["accepted"]
    pending = []
    jobs = image_jobs(root)
    for file in list(accepted):
        if file not in jobs:
            del accepted[file]
    for name,job in jobs.items():
        file = path_in(root,name)
        cache = accepted.get(name)
        if (not cache or not file.is_file() or fingerprint(file)!=cache["image"]
                or cache["job"] != job_signature(root,job)
                or any(ref in pending for ref in job["refs"])):
            accepted.pop(name,None)
            pending.append(name)
    data["pending"] = pending
    if pending:
        todo=pending[0]
        action="复核已有图，合格后登记 " if (root/todo).is_file() else "生成并登记 "
        data.update(stage="逐镜出图",next=action+todo)
        return
    version = data.get("version","")
    if (VERSIONS.fullmatch(version) and data.get("rendered")==digest([data["planned"],accepted])
            and all((root/version/f).is_file() for f in ("review.jpg","MV.mp4","edit/cuts.csv","edit/cues.json"))
            and data.get("movie_sha256")==fingerprint(root/version/"MV.mp4")):
        if data.get("approved")==version:
            data.update(stage="完成",next="交付 "+version+"/MV.mp4，返修请另存新版本")
        else:
            data.update(stage="待复核",next="检查 "+version+"/review.jpg 和实际音画，再运行 done")
    else:
        data.update(stage="待合成",next="运行 finish，生成新版本")
