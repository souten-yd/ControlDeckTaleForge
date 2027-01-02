"""On-demand browser acceptance. Only a self-written fixture, private temporary data and fake SonicForge."""
import socket
import subprocess
import threading
import time

import uvicorn

from tests.test_cv_studio import Base, profile_answer
from backend.speakers.ai import FakeAI
from tests import flow_help

STORY = """月白の航路
架空 作者

第一章　星を渡る夜［＃「第一章　星を渡る夜」は中見出し］

　金色の波が、静かに船べりを叩いた。二十七歳の女性、澪が言った。
「ずいぶん遠くまで来たね」
　澪はランタンの火を少し絞った。
「あの星が消える前に、港へ帰ろう」
「もう少しだけ、ここにいたいな」
　風がやんだ。帆の向こうに白い月が浮かんでいた。
「じゃあ、あと五分だけ」
「お二人とも、そろそろ帰りましょう」
　二人は小さな船の上で空を見上げた。

第二章　夜明け［＃「第二章　夜明け」は中見出し］

　遠く、灯台の明かりが消えた。
"""


def seed(c, empty=False):
    c.sv.ai = FakeAI(lambda *_: profile_answer())
    wid = c.book(STORY)
    path = "/api/works/" + wid
    c.ok(c.c.put(path + "/title", json={"title": "月白の航路"}))
    if empty:
        c.sv.ai = FakeAI(lambda *_: "なし")
        c.sv.analyse(wid)
        c.assertEqual(c.sv.status(wid)["state"], "succeeded")
        c.person(wid, "澪", [0, 2])
        c.person(wid, "遥人", [3])
        q = c.sv._doc(wid)[1].quotes[1]
        c.sv.repo.save_labels(wid, [{"utt_id": q.utt_ids[0], "qid": q.qid, "idx": q.idx,
                                     "speaker": "_multi", "source": "analysis", "conf": 1.0}])
        return
    seed_cast(c, wid, path)
    c.ok(flow_help.narrate(c.c, wid), 202)
    flow_help.wait(c.app, wid)


def seed_cast(c, wid, path):
    for name, voice, desc, indexes in [
        ("澪", "花音", "20歳の女性。明るく透明感のある声。", [0, 2]),
        ("遥人", "千景", "24歳の男性。穏やかで低い声。", [1, 3]),
    ]:
        cv = c.designed(desc, name=voice)
        cid = c.person(wid, name, indexes)
        c.ok(c.c.put(f"{path}/speakers/characters/{cid}/voice", json={"cv_id": cv["id"]}))
    c.person(wid, "船長", [4])
    narrator = c.designed("35歳の女性。静かで柔らかい声。", name="月乃")
    c.ok(c.c.put(path + "/narration", json={"voice_id": narrator["voice_id"], "use_cast": True}))


def main():
    run("empty")
    run("assigned")
    run("outdated")


def run(scenario):
    c = Base()
    c.setUp()
    try:
        seed(c, empty=scenario == "empty")
        if scenario == "outdated":      # a voice is taken away after the book was read: the chapter keeps its last reading
            wid = c.c.get("/api/works").json()[0]["id"]
            cid = next(p["id"] for p in c.c.get(f"/api/works/{wid}/speakers/cast-voices").json()["characters"] if p["name"] == "遥人")
            c.ok(c.c.put(f"/api/works/{wid}/speakers/characters/{cid}/voice", json={"cv_id": None}))
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            server = uvicorn.Server(uvicorn.Config(c.app, log_level="warning"))
            thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 10
                while not server.started:
                    if not thread.is_alive() or time.monotonic() > deadline:
                        raise RuntimeError("test server failed to start")
                    time.sleep(.05)
                subprocess.run(["node", "tests/script_player.mjs", str(sock.getsockname()[1]), scenario], check=True, timeout=60)
            finally:
                server.should_exit = True
                thread.join(5)
    finally:
        c.doCleanups()


if __name__ == "__main__":
    main()
