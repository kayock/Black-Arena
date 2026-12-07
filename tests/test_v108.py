import json
import os
import signal
import subprocess
import sys
import time
import unittest

from tests.test_reliability import AppHarness
from black_arena.witness.recorder import verify_log

CHILD = """
import os,signal,sys
from black_arena.storage.db import Database
from black_arena.server.conductor import MatchRunner
from black_arena.__main__ import recover_interrupted
db=Database(sys.argv[1])
recover_interrupted(db)
def broadcast(event):
    if event['type']==sys.argv[3]:
        os.kill(os.getpid(),signal.SIGKILL)
runner=MatchRunner(sys.argv[2],db,broadcast=broadcast,turn_delay_ms=0)
assert runner.start()['ok']
assert runner.wait_finished(30)
db.close()
"""


class TestRelease(AppHarness):
    def setUp(self):
        super().setUp()
        self.ctx.db.set_setting("server", {"turn_delay_ms": 0})

    @unittest.skipUnless(os.name == "posix", "requires SIGKILL")
    def test_crash(self):
        for boundary in ("action_accepted", "score_final"):
            with self.subTest(boundary=boundary):
                mid = self.make_match(self.base, {})
                cmd = [sys.executable, "-c", CHILD, self.db.path, mid]
                self.assertEqual(subprocess.run(cmd+[boundary], timeout=40).returncode, -signal.SIGKILL)
                subprocess.run(cmd+["resume"], check=True, timeout=40)
                db = self.ctx.db
                self.assertEqual(db.get_match(mid)["status"], "completed")
                self.assertTrue(verify_log(db, mid)["intact"])
                events = db.get_events(mid)
                moves = [(e["turn"], e["actor"]) for e in events if e["type"]=="action_accepted"]
                self.assertCountEqual(moves, [(i,a) for i in range(1,21) for a in ("h1","g1")])
                scores = [e["payload"] for e in events if e["type"]=="score_final"]
                self.assertEqual(len(scores), 1)
                self.assertAlmostEqual(scores[0]["teams"]["purple"]-scores[0]["teams"]["orange"],45)
                self.assertEqual(db.query("PRAGMA integrity_check")[0]["integrity_check"],"ok")

    def test_cancel_drains(self):
        mid = self.make_match(self.base, {})
        self.world.openai.slow_seconds = 3
        self.api(self.base,"POST",f"/api/matches/{mid}/start")
        runner = self.ctx.runner(mid)
        deadline = time.monotonic()+5
        while not runner._workers and time.monotonic()<deadline:
            time.sleep(.01)
        self.assertTrue(runner._workers)
        time.sleep(.15)
        runner.terminate()
        self.assertTrue(runner.wait_finished(1))
        self.assertEqual(runner.drain_workers(0.6)["abandoned_threads"],0)
        before = self.ctx.db.get_events(mid)
        self.assertFalse(any(e["type"]=="action_accepted" for e in before))
        time.sleep(3)
        self.assertEqual(before,self.ctx.db.get_events(mid))
        self.assertFalse(self.ctx.db.get_match(mid)["winner"])

    def test_mirrored_positions(self):
        scripts = {m: ['{"verb":"inspect","params":{"target":"room_a"}}'] for m in ("mp","mo")}
        source = self.ctx.db.get_match(self.make_match(self.base,scripts))
        for owner in ("purple","orange"):
            scenario = self.ctx.db.get_scenario("sandbox_blank")["definition"]
            scenario.update(id="mirror_"+owner, max_turns=3)
            scenario["world"]["artifacts"][0]["owner_team"] = owner
            scenario["objectives"] = []
            self.api(self.base,"POST","/api/scenarios",scenario)
            rival = "orange" if owner=="purple" else "purple"
            roster = {owner:source["roster"]["purple"], rival:source["roster"]["orange"]}
            for side in roster.values():
                side["agents"][0]["start_location"]="room_a"
            body = dict(roster=roster, scenario_id=scenario["id"], execution_mode="fixture",seed=42)
            _, result = self.api(self.base,"POST","/api/matches",body)
            mid = result["match"]["id"]
            self.api(self.base,"POST",f"/api/matches/{mid}/start")
            match = self.wait_status(self.base,mid,("completed",))
            ev = self.ctx.db.get_events(mid)
            moves = [(e["turn"],e["actor"]) for e in ev if e["type"]=="action_accepted"]
            self.assertCountEqual(moves,[(i,a) for i in range(1,4) for a in ("g1","h1")])
            score = next(e["payload"] for e in ev if e["type"]=="score_final")
            self.assertEqual(match["winner"],owner)
            self.assertAlmostEqual(score["teams"][owner]-score["teams"][rival],3+25)
            print(owner, moves, score["teams"])
