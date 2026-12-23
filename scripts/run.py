"""Start, resume and checkpoint a lyric MV production. Run --help for commands."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from _mvfiles import dump_json, fingerprint, load_json
from progress import (VERSIONS, archive, create, digest, image_jobs, known, lock, path_in,
                      plan_signature, reconcile, save, select, state, verify_sources, job_signature)

HERE = Path(__file__).resolve().parent
DEFAULT = "整曲选第一段完整副歌，已剪好的短片段按来段制作"


def config():
    c = {}
    home = Path.home()/".cache"
    for p in [home/"cel-lyric-mv"/"tools.json", home/"lyric-mv"/"tools.json"]:
        if p.is_file():
            c.update(load_json(p))
    for k in ("render","model","asr","ffmpeg","ffprobe"):
        if v := os.environ.get("LYRIC_MV_"+k.upper()):
            c[k]=v
    for k in ("render","asr","ffmpeg","ffprobe"):
        if c.get(k) and not shutil.which(c[k]):
            c.pop(k)
    c.setdefault("render",sys.executable)
    c.setdefault("asr",c["render"])
    c.setdefault("ffmpeg",shutil.which("ffmpeg") or "ffmpeg")
    return c


def call(python,tool,*args,utf8=1):
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8=str(utf8),
               PYTHONDONTWRITEBYTECODE="1")
    subprocess.run([str(python),str(HERE/tool),*map(str,args)],env=env,check=True)


def ingest(root,d,args,c):
    files=[path_in(root,i["path"]) for i in d["inputs"]]
    cmd=[root,"--resume","--song",files[0],"--refs",*files[1:],"--ffmpeg",c["ffmpeg"]]
    if args.transcript:
        cmd.extend(["--transcript",args.transcript.resolve(strict=True)])
    d.update(stage="导入中",next="如中断，运行 ingest")
    save(root,d)
    call(sys.executable,"locate.py",*cmd)
    d.update(stage="听歌定位",next="读取 listen.wav 核对主唱和选段")
    save(root,d)
    if not (args.no_asr or args.transcript or (root/"transcript.json").is_file()):
        model=c.get("model")
        if model and Path(model).is_dir():
            try:
                call(c["asr"],"locate.py",*cmd,"--model",model,utf8=c.get("asr_utf8",1))
            except subprocess.CalledProcessError:
                d["notes"].append("本地语音识别未完成。可补录转写或听 listen.wav 手工标记。")
        else:
            print("No local ASR model configured. Listen to listen.wav to choose the excerpt.")


def register(root,d,args,c):
    jobs=image_jobs(root)
    name="plates/"+args.plate.removeprefix("plates/")
    if name not in jobs:
        raise ValueError("请按 jobs.json 给出图名，例如 001.png")
    job=jobs[name]
    if any(ref in d["pending"] for ref in job["refs"]):
        raise ValueError("先验收该图引用的前镜")
    image=path_in(root,name)
    src=(args.file or image).resolve(strict=True)
    # Verify and normalize actual image bytes before publishing a PNG.
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        png=Path(tmp)/"check.png"
        runner = """from PIL import Image, ImageOps
import sys
with Image.open(sys.argv[1]) as im:
    im.load()
    if min(im.size)<16: raise ValueError("image too small")
    if getattr(im, "n_frames", 1) != 1: raise ValueError("use a still image")
    if "A" in im.getbands() and not im.getchannel("A").getextrema()[1]:
        raise ValueError("transparent image")
    ImageOps.exif_transpose(im).convert("RGB").save(sys.argv[2])
"""
        subprocess.run([str(c["render"]),"-c",runner,str(src),str(png)],check=True)
        if not image.exists() or fingerprint(png)!=fingerprint(image):
            archive(root,image)
            png.replace(image)
    d["accepted"][name]={"image":fingerprint(image),"job":job_signature(root,job)}


def run_step(root,d,args,c):
    cmd=args.command
    verify_sources(root,d)
    if cmd=="start":
        if not ((root/"listen.wav").exists() and (root/"input.json").exists()):
            ingest(root,d,args,c)
    elif cmd=="ingest":
        ingest(root,d,args,c)
    elif cmd=="plan":
        path=root/"story.json"
        if args.story:
            story=load_json(args.story)
            if not isinstance(story,dict) or not story.get("shots"):
                raise ValueError("分镜文件格式不正确")
            if path.exists() and load_json(path)!=story:
                archive(root,path)
            dump_json(path,story)
        story=load_json(path)
        d.update(stage="规划中",next="如中断，校对分镜后再运行 plan")
        save(root,d)
        call(c["render"],"produce.py",root,"plan","--ffmpeg",c["ffmpeg"])
        d["range"]=f"原曲 {story['start']} 至 {story['end']} 秒，片头 {story.get('intro',0)} 秒，共 {len(story['shots'])} 镜。"
        d.update(planned=plan_signature(root),style=story["style"])
    elif cmd=="plate":
        if d.get("planned")!=plan_signature(root):
            raise ValueError("请先运行 plan")
        reconcile(root,d)
        register(root,d,args,c)
    elif cmd=="finish":
        reconcile(root,d)
        if d["stage"] in ("完成","待复核") and not args.rerender:
            print("已存在完整版本，跳过重复渲染。")
            return
        if d["stage"] not in ("待合成","完成","待复核"):
            raise ValueError(d["next"])
        d.update(stage="合成中",next="如中断，检查版本目录后运行 finish")
        save(root,d)
        existing = {p for p in root.iterdir() if VERSIONS.fullmatch(p.name)}
        probe = ["--ffprobe",c["ffprobe"]] if c.get("ffprobe") else []
        call(c["render"],"produce.py",root,"finish","--ffmpeg",c["ffmpeg"],*probe)
        versions=[p for p in root.iterdir() if VERSIONS.fullmatch(p.name) and p not in existing]
        if len(versions)!=1 or not (versions[0]/"review.jpg").is_file():
            raise ValueError("请核查新版本目录")
        folder=versions[0]
        # Versioned inputs are retained even if this optional handoff needs a retry.
        d.update(version=folder.name, rendered=digest([plan_signature(root),d["accepted"]]),
                 movie_sha256=fingerprint(folder/"MV.mp4"),approved=None)
        d.update(stage="帧表导出",next="运行 tables 补齐帧表，无需重新渲染")
        save(root,d)
        tables(root,d)
    elif cmd=="tables":
        tables(root,d)
    elif cmd=="done":
        reconcile(root,d)
        if d["stage"]!="待复核" or not args.note.strip():
            raise ValueError("先完成技术检查、查看抽帧并回听成片，再写复核结论")
        d["approved"]=d["version"]
    if getattr(args,"note",None):
        d["notes"].append(args.note.strip()[:1000])
    reconcile(root,d)
    if cmd not in ("save","start","resume"):
        d.pop("handoff",None)
    if getattr(args,"next",None) is not None:
        d["handoff"]=args.next[:500].strip()
    if d["stage"]=="待合成" and d.get("version") and not (root/d["version"]/"edit/cuts.csv").is_file():
        d.update(stage="帧表导出",next="运行 tables 补齐帧表")
    if d.get("handoff"):
        d["next"]=d["handoff"]+"。文件检查结果　"+d["next"]


def tables(root,d):
    if not VERSIONS.fullmatch(d.get("version","")):
        raise ValueError("没有已渲染的版本")
    folder=path_in(root,d["version"])
    edit=folder/"edit"
    if not edit.exists():
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            call(sys.executable,"bridge.py",folder/"story.json",Path(tmp)/"edit")
            (Path(tmp)/"edit").rename(edit)


def cli():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,default=Path("MV工程"),help="本工作区的工程总目录")
    sub=p.add_subparsers(dest="command",required=True)
    start=sub.add_parser("start",help="带歌曲和一张或多张参考图建档，相同输入可续做")
    start.add_argument("--song",type=Path,required=True)
    start.add_argument("--refs",type=Path,nargs="+",required=True)
    start.add_argument("--target",default=DEFAULT)
    start.add_argument("--new",action="store_true",help="即使素材相同也另建工程")
    sub.add_parser("list")
    parsers={}
    for name in ["resume","ingest","plan","plate","save","finish","tables","done"]:
        q=parsers[name]=sub.add_parser(name)
        if name=="resume":
            q.add_argument("project",type=Path,nargs="?")
            q.add_argument("--all",action="store_true",help="仅在用户明确要求跨工作区续做时使用")
        else:
            q.add_argument("project",type=Path)
        q.add_argument("--note",required=name=="done")
    for q in [start,parsers["ingest"]]:
        q.add_argument("--no-asr",action="store_true")
        q.add_argument("--transcript",type=Path)
    parsers["plan"].add_argument("--story",type=Path)
    parsers["plate"].add_argument("plate")
    parsers["plate"].add_argument("--file",type=Path)
    parsers["save"].add_argument("--next")
    parsers["finish"].add_argument("--rerender",action="store_true")
    return p.parse_args()


def main():
    args=cli()
    base=args.root.resolve()
    if args.command=="list":
        for root,d in known(base):
            if root.parent==base:
                print(d["stage"],str(root),d["target"])
        return
    if args.command=="start":
        if base.is_relative_to(HERE.parent):
            raise ValueError("请在工作区运行，工程目录必须在技能仓库之外")
        root=create(base,args.song,args.refs,args.target,args.new)
    elif args.command=="resume" and args.project is None:
        root=select(base,global_scope=args.all)
        if not root:
            raise ValueError("未找到可直接续做的工程。新作需要附歌曲和人物图，旧作可指定工程目录。")
    else:
        root=args.project.resolve(strict=True)
    print("工程目录",root,flush=True)
    with lock(root):
        d=state(root)
        try:
            run_step(root,d,args,config())
            d.pop("error",None)
        except (Exception,KeyboardInterrupt) as exc:
            d["error"]=f"{type(exc).__name__} {exc}"[:480]
            save(root,d)
            raise
        save(root,d)
        print(d["stage"],d["next"])
        if d.get("version"):
            print(root/d["version"]/"MV.mp4")


if __name__=="__main__":
    try:
        main()
    except (ValueError,KeyError,OSError,TypeError,subprocess.CalledProcessError) as e:
        sys.exit(str(e))
