"""Ingest a song and references. Optionally locate a supplied lyric range in a transcript."""
import argparse, json, shutil, subprocess as sp, wave, unicodedata, sys
from tempfile import TemporaryDirectory
from pathlib import Path
from difflib import SequenceMatcher
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _mvfiles import dump_json as dump, load_json as read, fingerprint, local_name

def text(s):
    s=unicodedata.normalize("NFKC",s).lower()
    return ''.join(c for c in s if c.isalnum())
def sounds(s):
    try:
        from pypinyin import lazy_pinyin
        return [lazy_pinyin(c,errors='default')[0] for c in s]
    except ImportError:return list(s)
def chars(rows):
    result=[]
    for r in rows:
        for w in r.get('words') or [dict(w=r['t'],s=r['s'],e=r['e'])]:
            t=text(w['w'])
            d=(w['e']-w['s'])/max(len(t),1)
            for i,ch in enumerate(t):
                result.append([ch,round(w['s']+i*d,4),round(w['s']+(i+1)*d,4)])
    return result
def matches(seq,query):
    q=text(query)
    if not q:return []
    n=len(q); a=sounds(q); b=sounds(seq)
    # Rank near-matches and suppress duplicate windows for the same occurrence.
    found=[]
    for i in range(len(b)):
        if b[i] not in a[:2] and b[i+1:i+2]!=a[1:2] and n>3:continue
        best=(0,0)
        for size in range(max(1,n-min(4,n//3)),min(len(b)-i,n+min(4,n//3))+1):
            v=SequenceMatcher(None,a,b[i:i+size],autojunk=False).ratio()
            if v<.43:continue
            u=SequenceMatcher(None,q,seq[i:i+size],autojunk=False).ratio()
            best=max(best,(round(.7*v+.3*u,4),size))
        if best[0]>=.50:found.append((best[0],i,i+best[1]))
    result=[]
    for v,i,j in sorted(found,key=lambda x:(-x[0],x[1])):
        if all(abs(i-k)>=max(1,n*.62) for _,k,_ in result):result.append((v,i,j))
    return result[:32]
def rank(rows,left,right,full):
    letters=chars(rows)
    if not left or not right:
        return [], letters
    seq=''.join(x[0] for x in letters)
    options=[]
    ends=matches(seq,right)
    for x,i,j in matches(seq,left):
        for y,k,l in ends:
            if k<i or l<j or (text(left)!=text(right) and l<=i):continue
            # Pair with the nearest plausible ending instead of a later repeated chorus.
            if any(j<=a<k and val>=y-.12 for val,a,_ in ends):continue
            quality=(x+y)/2
            if full:
                quality=.55*quality+.45*SequenceMatcher(None,text(full),seq[i:l],autojunk=False).ratio()
            options.append(dict(start=letters[i][1],end=letters[l-1][2],score=round(quality,3),
                left=seq[i:j],right=seq[k:l],heard=seq[i:l],span=[i,l]))
    kept=[]
    for item in sorted(options,key=lambda x:(-x['score'],x['end']-x['start'],x['start'])):
        i,j=item['span']
        if not any(abs(i-q['span'][0])<=len(text(left))*.4 and abs(j-q['span'][1])<=len(text(right))*.4 for q in kept):
            kept.append(item)
    return kept[:12],letters

def ingest(a):
    root = a.project.resolve()
    song = a.song.resolve()
    sources = [f.resolve() for f in a.refs]
    if any(not f.is_file() for f in [song, *sources]):
        raise ValueError("Missing song or reference")
    full = a.lyrics.read_text("utf-8-sig").strip() if a.lyrics else ""
    left = a.first or text(full)[:12]
    right = a.last or text(full)[-12:]
    if (a.lyrics or a.first is not None or a.last is not None) and not (text(left) and text(right)):
        raise ValueError("Use a non-empty lyric file, both lyric anchors, or neither")
    if root.exists() and not a.resume:
        raise ValueError("Project exists. Use --resume with the same sources or choose a new folder")
    root.mkdir(parents=True, exist_ok=a.resume)
    for folder in ("refs", "plates"):
        if (root / folder).resolve().parent != root:
            raise ValueError("Project subfolder points outside the project: " + folder)
    info = root / "input.json"
    old = read(info) if info.exists() else None
    transcript = root / "transcript.json"
    matches_path = root / "matches.json"
    supplied = read(a.transcript) if a.transcript else None
    if a.transcript and not isinstance(supplied, list):
        raise ValueError("Transcript must be an array of timestamped rows")
    if transcript.exists() and a.transcript and read(transcript) != supplied:
        raise ValueError("Different transcript. Choose a new project")
    listen = root / "listen.wav"
    files = [f"refs/R{j:02d}{f.suffix.lower()}" for j, f in enumerate(sources, 1)]
    song_id = fingerprint(song)
    ref_ids = [fingerprint(f) for f in sources]
    if old is not None:
        same_song = (old["song_sha256"] == song_id if "song_sha256" in old
                     else (root / old["song"]).resolve() == song)
        if not same_song or old["refs"] != files or old.get("refs_sha256", ref_ids) != ref_ids:
            raise ValueError("Different song or references. Choose a new project")
        anchors = (old.get("first", ""), old.get("last", ""), old.get("lyrics", ""))
        if any(anchors):
            if (left or right) and anchors != (left, right, full):
                raise ValueError("Different lyric anchors. Choose a new project")
            left, right, full = anchors
    elif any((root / name).exists() for name in ("transcript.json", "matches.json", "plan.json", "jobs.json")):
        raise ValueError("Cannot verify existing project results without input.json")
    for name, expected in zip(files, ref_ids):
        path = root / name
        if path.is_symlink() or (path.exists() and fingerprint(path) != expected):
            raise ValueError("Refusing to replace a different reference: " + name)
    ff = a.ffmpeg or (old or {}).get("ffmpeg", "ffmpeg")
    executable = shutil.which(ff)
    if executable:
        ff = str(Path(executable).resolve())
    # Stage work in the project filesystem. An interrupted decode never leaves a partial listen.wav.
    with TemporaryDirectory(prefix=".ingest-", dir=root) as tmp:
        tmp = Path(tmp)
        candidate = listen
        if old is None or not listen.exists():
            candidate = tmp / "listen.wav"
            sp.run([ff, "-nostdin", "-v", "error", "-n", "-protocol_whitelist", "file,pipe",
                    "-i", str(song), "-map", "0:a:0", "-ac", "1", "-ar", "16000",
                    "-c:a", "pcm_s16le", str(candidate)], check=True)
        with wave.open(str(candidate), "rb") as wf:
            if not wf.getnframes() or (wf.getframerate(), wf.getnchannels(), wf.getsampwidth()) != (16000, 1, 2):
                raise ValueError("Empty or invalid listening WAV")
            dur = wf.getnframes() / wf.getframerate()
        wav_id = fingerprint(candidate)
        if old and old.get("listen_sha256", wav_id) != wav_id:
            raise ValueError("Listening WAV differs from the saved project")
        if candidate != listen and listen.exists() and fingerprint(listen) != wav_id:
            raise ValueError("Refusing to replace unrelated listen.wav")
        for folder in ("refs", "plates"):
            (root / folder).mkdir(exist_ok=True)
        for src, name, expected in zip(sources, files, ref_ids):
            if not (root / name).exists():
                staged = tmp / Path(name).name
                shutil.copyfile(src, staged)
                if fingerprint(staged) != expected:
                    raise ValueError("Source changed while copying: " + name)
                staged.replace(root / name)
        if not listen.exists():
            candidate.replace(listen)
    meta = dict(old or {})
    meta.update(song=local_name(song, root), refs=files, first=left, last=right, lyrics=full,
                duration=dur, ffmpeg=ff, song_sha256=song_id, refs_sha256=ref_ids, listen_sha256=wav_id)
    if old != meta:
        dump(info, meta)
    print("Project", root, "seconds", dur, flush=True)
    if transcript.exists():
        rows = read(transcript)
        # Don't rerank a valid saved result just because the second python
        # environment has a different optional transliteration package.
        if old == meta and matches_path.is_file():
            previous = read(matches_path)
            if (isinstance(previous.get("candidates"), list)
                    and previous.get("chars") == chars(rows)
                    and previous.get("anchors") == [left, right, full]):
                print("Reusing saved transcript and matches.")
                return
    elif a.transcript:
        rows = supplied
    elif a.model:
        if not Path(a.model).is_dir():
            raise ValueError("--model must point to a local faster-whisper directory")
        from faster_whisper import WhisperModel
        model=WhisperModel(a.model,device='cpu',compute_type='int8',local_files_only=True)
        segs,_=model.transcribe(str(listen),language=a.language,word_timestamps=True,vad_filter=False,
            condition_on_previous_text=False,beam_size=5,initial_prompt='以下是一首中文歌曲的歌词，使用简体中文。' if a.language=='zh' else None)
        rows=[dict(s=s.start,e=s.end,t=s.text,source="asr-unverified",
                   no_speech_prob=round(float(s.no_speech_prob),4),
                   avg_logprob=round(float(s.avg_logprob),4),
                   words=[dict(s=w.start,e=w.end,w=w.word) for w in s.words or []]) for s in segs]
        print("Draft ASR only. Confirm every line against the original vocal before planning.")
    else:
        if not matches_path.exists():
            dump(matches_path, {"candidates": [], "chars": []})
        print("No transcript. Listen to listen.wav and record the actual sung section in story.json.")
        return
    if not isinstance(rows, list):
        raise ValueError("Transcript must be an array of timestamped rows")
    options, letters = rank(rows, left, right, full)
    if not transcript.exists():
        dump(transcript, rows)
    dump(matches_path, dict(candidates=options, chars=letters, anchors=[left, right, full]))
    if not left:
        print(f"{len(letters)} transcript characters. No requested range, no automatic section selected.")
    else:
        print(json.dumps(options[:4],ensure_ascii=False,indent=2) if options else "No reliable pair. Listen and mark manually.")


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('project',type=Path)
    p.add_argument('--song',type=Path,required=True)
    p.add_argument('--refs',type=Path,nargs='+',required=True)
    p.add_argument('--first');p.add_argument('--last');p.add_argument('--lyrics',type=Path)
    p.add_argument('--model',help='Local faster-whisper model folder')
    p.add_argument('--language',help='e.g. zh or en, otherwise auto')
    p.add_argument('--transcript',type=Path);p.add_argument('--ffmpeg')
    p.add_argument('--resume', action='store_true', help='Reuse a project folder with the same sources')
    a=p.parse_args()
    try:
        ingest(a)
    except (OSError, ValueError, KeyError, TypeError, ImportError, wave.Error, EOFError, sp.CalledProcessError) as exc:
        p.error(str(exc))
if __name__=='__main__':main()
