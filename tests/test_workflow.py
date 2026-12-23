"""Offline recovery and media integration test. Run with the render Python."""
import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

RUN = Path(__file__).resolve().parents[1]/"scripts"/"run.py"


def read(p):
    return json.loads(p.read_text("utf-8-sig"))


class Workflow(unittest.TestCase):
    def setUp(self):
        box=tempfile.TemporaryDirectory()
        self.addCleanup(box.cleanup)
        self.dir=Path(box.name)
        self.env=dict(os.environ, LYRIC_MV_HOME=str(self.dir/"local"),
                      LYRIC_MV_RENDER=sys.executable, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        ff=os.environ.get("LYRIC_MV_FFMPEG") or shutil.which("ffmpeg")
        if not ff:
            self.skipTest("FFmpeg required")
        self.env["LYRIC_MV_FFMPEG"]=str(ff)
        for src,name in [("sine=frequency=330:duration=2.5","片段.wav"),
                         ("testsrc2=duration=0.03:size=640x360","A.png"),
                         ("smptebars=duration=0.03:size=640x360","B.png")]:
            subprocess.run([ff,"-loglevel","error","-f","lavfi","-i",src,
                            str(self.dir/name)],check=True)
        self.start=["start","--song","片段.wav","--refs","A.png","--no-asr"]
        self.step(*self.start)
        self.p=next((self.dir/"MV工程").iterdir())
        self.data={"start":0,"end":2.2,"size":[640,360],"fps":60,"draw":False,
                   "style":"Test pattern","cast":{"A":{"identity":"test","refs":[1]}},
                   "shots":[{"at":0,"meaning":"opening","frame":"wide","roles":["A"]},
                            {"at":1.02,"meaning":"detail","frame":"close","match":1,"roles":["A"]}],
                   "lines":[{"text":"One","at":.12,"off":1},{"text":"Two","at":1.1,"off":2.13}]}

    def step(self,*args,success=True):
        r=subprocess.run([sys.executable,"-B",RUN,*args],cwd=self.dir,env=self.env,
                         encoding="utf8",capture_output=True,timeout=100)
        self.assertEqual(r.returncode==0,success, r.stdout+r.stderr)
        return r.stdout

    def plan(self):
        (self.dir/"story.json").write_text(json.dumps(self.data),"utf8")
        self.step("plan",self.p,"--story","story.json")

    def log(self):
        return read(self.p/"progress.json")

    def test_recovery(self):
        self.assertTrue((self.p/"续做.md").is_file())
        self.assertEqual(read(self.p/"input.json")["song"],"sources/song.wav")
        self.step(*self.start)
        self.assertEqual(len(list(self.p.parent.iterdir())),1)
        self.plan()
        self.step("plate",self.p,"002.png","--file","B.png",success=False)
        self.step("plate",self.p,"001.png","--file","A.png")
        self.step("save",self.p,"--note","Keep anchors","--next","Check light")
        self.step("resume")
        self.assertIn("Check light",self.log()["next"])
        self.assertEqual(self.log()["pending"],["plates/002.png"])
        self.assertIn("Keep anchors",(self.p/"续做.md").read_text("utf8"))
        self.step("plate",self.p,"002.png","--file","B.png")
        self.assertNotIn("Check light",self.log()["next"])
        self.data["shots"][0]["frame"]="replace"
        self.plan()
        self.assertEqual(len(self.log()["pending"]),2)
        self.step("plate",self.p,"001.png")
        self.step("plate",self.p,"002.png")
        (self.p/"plates/002.png").write_bytes(b"broken")
        self.step("resume")
        self.assertEqual(self.log()["pending"],["plates/002.png"])
        self.step("finish",self.p,success=False)
        self.step(*self.start,"--new")
        self.step("resume",success=False)
        self.step("resume",self.p)

    def test_restricted_index(self):
        # Unwritable home cache on a machine that only permits workspace writes.
        blocked=self.dir/"not-a-folder"
        blocked.write_text("keep",encoding="utf8")
        self.env["LYRIC_MV_HOME"]=str(blocked)
        self.step(*self.start,"--new","--target","Second")
        second=next(p for p in self.p.parent.iterdir() if p != self.p)
        self.step("save",second,"--note","checkpoint")
        self.step("resume",second)
        self.assertIn("checkpoint",(second/"续做.md").read_text("utf8"))
        self.assertIn("Second",self.step("list"))
        self.assertEqual(blocked.read_text("utf8"),"keep")

    def test_render(self):
        self.plan()
        self.step("plate",self.p,"001.png","--file","A.png")
        self.step("plate",self.p,"002.png","--file","B.png")
        self.step("finish",self.p)
        self.assertEqual(self.log()["stage"],"待复核")
        v=self.p/"v001"
        self.assertTrue((v/"MV.mp4").stat().st_size>1000)
        self.assertTrue((v/"review.jpg").exists())
        with (v/"edit/cuts.csv").open(encoding="utf-8-sig") as f:
            cuts=list(csv.reader(f))
        self.assertEqual([cuts[1][0],cuts[1][1],cuts[2][0],cuts[2][1]],["0","61","61","132"])
        self.step("done",self.p,"--note","Synthetic fixture")
        self.step("finish",self.p)
        self.assertFalse((self.p/"v002").exists())
        self.assertEqual(self.log()["stage"],"完成")
        self.step(*self.start)
        self.assertEqual(self.log()["stage"],"完成")
        self.step("finish",self.p,"--rerender")
        self.assertTrue((self.p/"v002/MV.mp4").exists())
        self.assertTrue((v/"MV.mp4").exists())
        self.assertEqual(self.log()["stage"],"待复核")


if __name__=="__main__":
    unittest.main(verbosity=2)
