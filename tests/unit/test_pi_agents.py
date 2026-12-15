"""pi-agents: status categories, screen fallback, rows, Waybar and notify gating.

tmux, hyprctl and notify-send are never called: the module's sh/panes and the
status directory are replaced with fakes.
"""
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest

BIN = Path(__file__).resolve().parents[2] / "bin"


def load(name, modname):
    loader = importlib.machinery.SourceFileLoader(modname, str(BIN / name))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


PA = load("pi-agents", "pi_agents")
PJ = load("pr-jump", "pr_jump_t")

FOOTER = "────────────────────\n~/repo\n↑10k ↓2k $1.20\nmodel\n"


def editor(top="────────────────────", text=""):
    return f"Assistant reply\n{top}\n{text}\n{FOOTER}"


class ScreenTest(unittest.TestCase):
    def test_idle(self):
        self.assertEqual(PA.classify_screen(editor()), "idle")

    def test_working_any_label(self):
        self.assertEqual(PA.classify_screen(editor("── ⠋ Working ───────")), "working")
        self.assertEqual(PA.classify_screen(editor("── ⠇ Retrying ───────")), "working")

    def test_compacting_is_working_not_a_dialog(self):
        s = "x\n── ⠹ Auto-compacting... (escape to cancel) ────\n\n" + FOOTER
        self.assertEqual(PA.classify_screen(s), "working")

    def test_parked_on_wait(self):
        s = "Waiting in the background. (/wait-for to list or cancel)\n" + editor()
        self.assertEqual(PA.classify_screen(s), "parked")
        self.assertEqual(PA.classify_screen(editor().replace("model", "model ⏳ ci #1 0/3")), "parked")

    def test_dialog_needs(self):
        self.assertEqual(PA.classify_screen("Choose\nEnter to select · Esc to cancel"), "needs")

    def test_overlay_other(self):
        s = "› • assistant: hi\n  (12/12)\n" + FOOTER
        self.assertEqual(PA.classify_screen(s), "other")

    def test_fresh_session_footer(self):
        s = "────────\n\n────────\n/tmp\n0.0%/1.0M (auto)   (anthropic) m\n"
        self.assertEqual(PA.classify_screen(s), "idle")

    def test_unknown(self):
        self.assertIsNone(PA.classify_screen("$ ls\n"))

    def test_old_spinner_ignored(self):
        self.assertEqual(PA.classify_screen("── ⠋ Working ─────\n" + "x\n" * 20 + editor()), "idle")

    def test_editor_empty(self):
        self.assertTrue(PA.editor_empty(editor()))
        self.assertFalse(PA.editor_empty(editor(text="half typed")))
        self.assertFalse(PA.editor_empty("no editor"))


class CategoryTest(unittest.TestCase):
    def st(self, state, **kw):
        return {"state": state, "waits": {"ci": 0, "wait_for": 0}, "question": False, **kw}

    def test_categories(self):
        c = PA.categorize
        self.assertEqual(c(self.st("blocked")), "needs")
        self.assertEqual(c(self.st("error")), "needs")
        self.assertEqual(c(self.st("done", question=True)), "needs")
        self.assertEqual(c(self.st("done")), "done")
        self.assertEqual(c(self.st("idle")), "idle")
        self.assertEqual(c(self.st("working")), "working")
        self.assertEqual(c(self.st("done", waits={"ci": 1, "wait_for": 0})), "parked")
        self.assertEqual(c(self.st("done", question=True, waits={"ci": 0, "wait_for": 2})), "parked")
        self.assertEqual(c(self.st("blocked", waits={"ci": 1, "wait_for": 0})), "needs")


class AgentsTest(unittest.TestCase):
    """agents() over a fake tmux with one exact (pi-status) and one screen pane."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.status = root / "pi-status"; self.status.mkdir()
        self.saved = (PA.STATUS_DIR, PA.STATE, PA.find_pi_pid, PA.PJ.panes, PA.sh, PA.PJ.pi_session_file, PA.PJ.LANES, PA.REGISTRY)
        PA.STATUS_DIR, PA.STATE, PA.REGISTRY = self.status, root, root / "registry"
        PA.PJ.LANES = root / "lanes"
        pids = {"100": 1, "200": 2}
        PA.find_pi_pid = lambda pane_pid: pids.get(str(pane_pid))
        PA.PJ.panes = lambda: [
            dict(id="%1", sess="S", win="1", pane="1", wname="exact", wid="@1", pid="100", cwd="/", cmd="pi"),
            dict(id="%2", sess="S", win="2", pane="1", wname="screen", wid="@2", pid="200", cwd="/", cmd="pi"),
            dict(id="%3", sess="S", win="3", pane="1", wname="shell", wid="@3", pid="300", cwd="/", cmd="zsh"),
        ]
        PA.sh = lambda *a, **k: editor() if a[:2] == ("tmux", "capture-pane") else ""
        PA.PJ.pi_session_file = lambda pid: None
        now = time.time() * 1000
        (self.status / "1.json").write_text(json.dumps({
            "state": "done", "question": True, "since": now - 120_000, "last": "Merge it?",
            "waits": {"ci": 0, "wait_for": 0, "labels": []}}))

    def tearDown(self):
        (PA.STATUS_DIR, PA.STATE, PA.find_pi_pid, PA.PJ.panes, PA.sh, PA.PJ.pi_session_file, PA.PJ.LANES, PA.REGISTRY) = self.saved
        self.tmp.cleanup()

    def test_rows(self):
        rows = PA.agents()
        self.assertEqual([a["id"] for a in rows], ["%1", "%2"])
        exact, screen = rows
        self.assertEqual((exact["cat"], exact["exact"], exact["why"]), ("needs", True, "asked a question"))
        self.assertEqual((screen["cat"], screen["exact"]), ("idle", False))
        line = PA.fmt(exact)
        self.assertIn("● needs", line)
        self.assertIn("2m", line)
        self.assertIn("Merge it?", line)
        self.assertIn("idle?", PA.fmt(screen))

    def test_pi_under_zsh_c_found_by_status_file(self):
        # `zsh -c "pi ..."`: tmux says zsh, but a live pi-status file names the pane.
        me = os.getpid()
        (self.status / f"{me}.json").write_text(json.dumps({
            "pid": me, "pane": "%3", "state": "done", "question": False, "since": 0,
            "last": "ok", "waits": {"ci": 0, "wait_for": 0, "labels": []}}))
        rows = {a["id"]: a for a in PA.agents()}
        self.assertIn("%3", rows)
        self.assertEqual((rows["%3"]["pi_pid"], rows["%3"]["cat"], rows["%3"]["exact"]), (me, "done", True))

    def live_status(self, pane, **kw):
        me = os.getpid()
        st = {"pid": me, "pane": pane, "state": "done", "question": False, "since": time.time() * 1000,
              "last": "ok", "cwd": "/w", "waits": {"ci": 0, "wait_for": 0, "labels": []}}
        st.update(kw)
        (self.status / f"{me}.json").write_text(json.dumps(st))

    def test_registry_sync_and_resumable(self):
        sess = Path(self.tmp.name) / "2026-01-01T00-00-00-000Z_abc.jsonl"
        sess.write_text("{}")
        self.live_status("%3", session_file=str(sess), state="working")
        PA.agents()
        reg = json.loads((PA.REGISTRY / "2026-01-01T00-00-00-000Z_abc.json").read_text())
        self.assertEqual((reg["pane"], reg["sess"], reg["wname"], reg["cwd"], reg["cat"]), ("%3", "S", "shell", "/w", "working"))
        self.assertEqual(PA.resumable(), [], "live: not resumable")
        (self.status / f"{os.getpid()}.json").unlink()  # pi gone without a deliberate exit
        self.assertEqual([d["key"] for d in PA.resumable()], ["2026-01-01T00-00-00-000Z_abc"])
        (PA.REGISTRY / "2026-01-01T00-00-00-000Z_abc.ended").write_text("x")
        self.assertEqual(PA.resumable(), [], "quit deliberately")
        (PA.REGISTRY / "2026-01-01T00-00-00-000Z_abc.ended").unlink()
        (PA.REGISTRY / "2026-01-01T00-00-00-000Z_abc.retired").write_text("x")
        self.assertEqual(PA.resumable(), [], "retired")

    def test_finished_and_closed_lanes_are_not_offered(self):
        sess = Path(self.tmp.name) / "s.jsonl"; sess.write_text("{}")
        PA.REGISTRY.mkdir()
        for key, cat, wname in (("busy", "working", "w1"), ("asks", "needs", "w2"), ("fin", "done", "w3"),
                                ("lane", "parked", "sub")):
            (PA.REGISTRY / f"{key}.json").write_text(json.dumps(
                {"session_file": str(sess), "seen": time.time(), "cat": cat, "sess": "S", "wname": wname}))
        PA.PJ.LANES.mkdir()
        (PA.PJ.LANES / "20260101T000000Z-1.json").write_text(json.dumps({"session": "S", "window": "sub", "status": "closed"}))
        self.assertEqual(sorted(d["key"] for d in PA.resumable()), ["asks", "busy"])
        self.assertEqual(sorted(d["key"] for d in PA.resumable(finished=True)), ["asks", "busy", "fin"])

    def test_resumable_skips_missing_file_and_old(self):
        PA.REGISTRY.mkdir()
        (PA.REGISTRY / "gone.json").write_text(json.dumps({"session_file": "/nope.jsonl", "seen": time.time()}))
        sess = Path(self.tmp.name) / "old.jsonl"; sess.write_text("{}")
        (PA.REGISTRY / "old.json").write_text(json.dumps({"session_file": str(sess), "seen": time.time() - 30 * 86400, "cat": "working"}))
        (PA.REGISTRY / "ms.json").write_text(json.dumps({"session_file": str(sess), "seen": time.time() * 1000, "cat": "working"}))
        self.assertEqual([d["key"] for d in PA.resumable()], ["ms"], "extension seeds seen in ms")

    def test_overdue_wait_needs_you(self):
        now = time.time() * 1000
        self.live_status("%3", waits={"ci": 0, "wait_for": 1, "labels": ["pane %9"], "items": [
            {"label": "pane %9", "since": now - 7_200_000, "deadline": now - 600_000}]})
        a = {x["id"]: x for x in PA.agents()}["%3"]
        self.assertEqual((a["cat"], a.get("overdue")), ("needs", True))
        self.assertIn("wait overdue: pane %9", a["why"])
        self.live_status("%3", waits={"ci": 0, "wait_for": 1, "labels": ["pane %9"], "items": [
            {"label": "pane %9", "since": now - 60_000, "deadline": now + 600_000}]})
        a = {x["id"]: x for x in PA.agents()}["%3"]
        self.assertEqual(a["cat"], "parked")
        self.assertIn("gives up", PA.fmt(a))

    def test_filters(self):
        self.assertEqual([a["id"] for a in PA.rows_for("needs", with_prs=False)], ["%1"])
        self.assertEqual(len(PA.rows_for("waiting", with_prs=False)), 2)

    def test_prune_dead_pid_files(self):
        dead = self.status / "999999999.json"
        dead.write_text("{}")
        old = time.time() - 3600
        os.utime(dead, (old, old))
        live = self.status / f"{os.getpid()}.json"
        live.write_text("{}")
        os.utime(live, (old, old))
        PA.prune()
        self.assertFalse(dead.exists())
        self.assertTrue(live.exists())

    def test_waybar(self):
        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            PA.waybar()
        out = json.loads(buf.getvalue())
        self.assertEqual(out["text"], "π 1")
        self.assertEqual(out["class"], "needs")
        self.assertIn("exact", out["tooltip"])


class GroupTest(unittest.TestCase):
    def a(self, i, pp="", cat="idle"):
        return dict(id=i, parent_pane=pp, cat=cat, wname=i, parent="coord" if pp else "")

    def ids(self, rows):
        return [(r["id"], r["depth"]) for r in rows]

    def test_children_follow_their_coordinator(self):
        rows = [self.a("%1"), self.a("%2"), self.a("%3", "%1"), self.a("%4", "%1")]
        self.assertEqual(self.ids(PA.group(rows)), [("%1", 0), ("%3", 1), ("%4", 1), ("%2", 0)])

    def test_family_sorts_by_most_urgent_member(self):
        rows = [self.a("%9", "%5", "needs"), self.a("%2"), self.a("%5")]
        self.assertEqual(self.ids(PA.group(rows)), [("%5", 0), ("%9", 1), ("%2", 0)])

    def test_nested_and_orphans(self):
        rows = [self.a("%1"), self.a("%2", "%1"), self.a("%3", "%2"), self.a("%4", "%77")]
        self.assertEqual(self.ids(PA.group(rows)), [("%1", 0), ("%2", 1), ("%3", 2), ("%4", 0)])

    def test_cycle_does_not_loop_or_drop(self):
        rows = [self.a("%1", "%2"), self.a("%2", "%1")]
        self.assertEqual(sorted(r["id"] for r in PA.group(rows)), ["%1", "%2"])

    def test_fmt_indents_child_and_drops_arrow(self):
        row = dict(self.a("%3", "%1"), depth=1, exact=True, since=None, sess="S", win="1", pane="1", why="", waits=[], last="")
        line = PA.fmt(row)
        self.assertIn("└ %3", line)
        self.assertNotIn("↖", line)


class LaneTest(unittest.TestCase):
    panes = [dict(id="%88", sess="Sw", win="1", wname="pi", wid="@1"),
             dict(id="%99", sess="Sw", win="2", wname="sub-x", wid="@2")]

    def test_lane_by_window_id_then_by_name(self):
        by_id = {"@2": {"task": "open"}}
        by_name = {("Sw", "sub-x"): {"task": "closed"}}
        self.assertEqual(PA.lane_for(self.panes[1], by_id, by_name)["task"], "open")
        self.assertEqual(PA.lane_for(self.panes[1], {}, by_name)["task"], "closed")
        self.assertEqual(PA.lane_for(self.panes[0], {}, by_name), {})

    def test_parent_live_pane_or_by_name(self):
        self.assertEqual(PA.parent_of({"parent_pane": "%88"}, self.panes), "%88")
        self.assertEqual(PA.parent_of({"parent_pane": "%495", "parent": "Sw:pi"}, self.panes), "%88")
        self.assertEqual(PA.parent_of({"parent_pane": "%495", "parent": "Gone:pi"}, self.panes), "")

    def test_load_lanes_indexes(self):
        with tempfile.TemporaryDirectory() as d:
            saved = PA.PJ.LANES
            PA.PJ.LANES = Path(d)
            try:
                Path(d, "20260101-a.json").write_text(json.dumps(dict(window_id="@2", status="closed", session="Sw", window="sub-x", task="old")))
                Path(d, "20260102-b.json").write_text(json.dumps(dict(window_id="@7", status="running", session="Sw", window="sub-x", task="new")))
                by_id, by_name = PA.load_lanes()
            finally:
                PA.PJ.LANES = saved
        self.assertEqual(list(by_id), ["@7"])
        self.assertEqual(by_name[("Sw", "sub-x")]["task"], "new")


class NotifyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = (PA.CACHE, PA.find_pane, PA.pane_in_view, PA.subprocess.run,
                      PA.subprocess.Popen, PA.PJ.jump, PA.wofi)
        PA.CACHE = Path(self.tmp.name)
        self.pane = dict(id="%5", sess="S", win="2", pane="1", wname="agent")
        self.alive = {"%5"}
        PA.find_pane = lambda pid: dict(self.pane, id=pid) if pid in self.alive else None
        self.calls, self.jumps, self.answer, self.nid, self.timeout = [], [], "", 41, False
        test = self

        class R:
            def __init__(s, out):
                s.stdout, s.returncode = out, 0

        def run(cmd, **kw):
            self.calls.append(cmd)
            return R("")

        class Popen:
            def __init__(s, cmd, **kw):
                test.calls.append(cmd)
                test.nid += 1
                s.nid = test.nid
                s.stdout = io.StringIO(f"{s.nid}\n")
                s.killed = False

            def communicate(s, timeout=None):
                if test.timeout and not s.killed:
                    raise PA.subprocess.TimeoutExpired("notify-send", timeout)
                return (test.answer, None)

            def kill(s):
                s.killed = True

        PA.subprocess.run = run
        PA.subprocess.Popen = Popen
        PA.PJ.jump = lambda p, from_terminal: self.jumps.append((p["id"], from_terminal))
        PA.wofi = lambda filt: self.calls.append(["wofi", filt])

    def tearDown(self):
        (PA.CACHE, PA.find_pane, PA.pane_in_view, PA.subprocess.run,
         PA.subprocess.Popen, PA.PJ.jump, PA.wofi) = self.saved
        self.tmp.cleanup()

    def sent(self):
        return [c for c in self.calls if c[0] == "notify-send"]

    def closed(self):
        return [c[-1] for c in self.calls if c[0] == "gdbus"]

    def test_in_view_is_silent_but_refreshes_waybar(self):
        PA.pane_in_view = lambda pid: True
        PA.notify("%5", "question", "Merge?")
        self.assertEqual(self.sent(), [])
        self.assertIn(["pkill", "-RTMIN+9", "waybar"], self.calls)

    def test_jump_action_and_rate_limit(self):
        PA.pane_in_view = lambda pid: False
        self.answer = "jump\n"
        PA.notify("%5", "error", "429")
        n = self.sent()[0]
        self.assertIn("jump=Jump", n)
        self.assertIn("default=Jump", n)
        self.assertIn("critical", n)
        self.assertEqual(self.jumps, [("%5", False)])
        self.assertEqual(PA._queue(), [])
        PA.notify("%5", "error", "again")
        self.assertEqual(len(self.sent()), 1, "second notification within a minute is dropped")

    def test_body_click_jumps(self):
        PA.pane_in_view = lambda pid: False
        self.answer = "default\n"
        PA.notify("%5", "question", "x")
        self.assertEqual(self.jumps, [("%5", False)])

    def test_dismiss_does_not_jump(self):
        PA.pane_in_view = lambda pid: False
        PA.notify("%5", "question", "x")
        self.assertEqual(len(self.sent()), 1)
        self.assertEqual(self.jumps, [])
        self.assertEqual(PA._queue(), [])

    def test_gone_pane(self):
        PA.pane_in_view = lambda pid: False
        PA.notify("%9", "question", "x")
        self.assertEqual(self.sent(), [])

    def test_pane_closed_before_click(self):
        PA.pane_in_view = lambda pid: False
        self.answer = "jump\n"
        real = PA.find_pane
        PA.find_pane = lambda pid, n=[0]: n.__setitem__(0, n[0] + 1) or (real(pid) if n[0] == 1 else None)
        PA.notify("%5", "question", "x")
        self.assertEqual(self.jumps, [])
        self.assertIn("closed", self.sent()[-1][-1])

    def test_ttl_closes_notification(self):
        PA.pane_in_view = lambda pid: False
        self.timeout = True
        PA.notify("%5", "question", "x")
        self.assertEqual(self.closed(), ["42"])
        self.assertEqual(self.jumps, [])
        self.assertEqual(PA._queue(), [])

    def test_jump_last_skips_dead_panes_and_closes(self):
        self.alive = {"%1", "%2"}
        PA._queue(lambda _: [{"pane": "%1", "nid": 7, "t": 1}, {"pane": "%2", "nid": 8, "t": 2},
                             {"pane": "%3", "nid": 9, "t": 3}])
        PA.jump_last()
        self.assertEqual(self.jumps, [("%2", False)])
        self.assertEqual(sorted(self.closed()), ["8", "9"])
        self.assertEqual([i["pane"] for i in PA._queue()], ["%1"])

    def test_jump_last_empty_falls_back_to_wofi(self):
        PA.jump_last()
        self.assertIn(["wofi", "needs"], self.calls)
        self.assertEqual(self.jumps, [])


def row(id, cat="done", state=None, since=0, **kw):
    return dict(dict(id=id, sess="S", win=id.strip("%"), pane="1", wname=f"w{id.strip('%')}", cat=cat,
                     state=state or cat, since=since, exact=True, why="", waits=[], last="", session=None), **kw)


class InboxTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = (PA.CACHE, PA.agents, PA.jump_to, PA.subprocess.run)
        PA.CACHE = Path(self.tmp.name)
        self.jumps, self.calls = [], []
        PA.jump_to = lambda pid: self.jumps.append(pid) or True
        PA.subprocess.run = lambda cmd, **kw: self.calls.append(cmd)
        self.rows = [row("%1", "done", since=1), row("%2", "needs", "done", since=5, question=True),
                     row("%3", "needs", "error", since=9), row("%4", "working"), row("%5", "parked"),
                     row("%6", "needs", "blocked", since=7), row("%7", "needs", "done", since=2, overdue=True)]
        PA.agents = lambda **kw: self.rows

    def tearDown(self):
        (PA.CACHE, PA.agents, PA.jump_to, PA.subprocess.run) = self.saved
        self.tmp.cleanup()

    def test_order_error_dialog_question_overdue_done(self):
        self.assertEqual([a["id"] for a in PA.inbox()], ["%3", "%6", "%2", "%7", "%1"])

    def test_next_cycles_and_restarts_when_answered(self):
        for _ in range(6):
            PA.next_agent()
        self.assertEqual(self.jumps, ["%3", "%6", "%2", "%7", "%1", "%3"])
        self.rows = [r for r in self.rows if r["id"] != "%3"]  # answered
        PA.next_agent()
        self.assertEqual(self.jumps[-1], "%6", "cursor gone: start from the top")

    def test_empty_inbox_says_so(self):
        self.rows = [row("%4", "working")]
        self.assertIsNone(PA.next_agent())
        self.assertEqual(self.jumps, [])
        self.assertIn("π inbox empty", self.calls[0])


class RetireTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.saved = (PA.REGISTRY, PA.close_pane, PA.forget)
        PA.REGISTRY = root / "registry"
        self.closed, self.forgot = [], []
        PA.close_pane = self.closed.append
        PA.forget = self.forgot.append
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                   GIT_COMMITTER_EMAIL="t@t", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")
        self.git = lambda *a, cwd=None: PA.subprocess.run(["git", *a], cwd=cwd or self.repo, env=env, check=True,
                                                         capture_output=True)
        self.bare, self.repo = root / "remote.git", root / "repo"
        PA.subprocess.run(["git", "init", "-q", "--bare", str(self.bare)], check=True, env=env)
        PA.subprocess.run(["git", "clone", "-q", str(self.bare), str(self.repo)], check=True, env=env, capture_output=True)
        (self.repo / "f").write_text("1")
        self.git("add", "f"); self.git("commit", "-qm", "init"); self.git("push", "-q", "origin", "HEAD")
        self.a = row("%1", "done", pi_cwd=str(self.repo), session=str(root / "2026_x.jsonl"))

    def tearDown(self):
        (PA.REGISTRY, PA.close_pane, PA.forget) = self.saved
        self.tmp.cleanup()

    def test_clean_pushed_idle_agent_retires(self):
        self.assertEqual(PA.retire_blockers(self.a, [self.a]), [])
        self.assertEqual(PA.retire("%1", rows=[self.a]), 0)
        self.assertEqual((self.closed, self.forgot), (["%1"], ["%1"]))
        self.assertTrue((PA.REGISTRY / "2026_x.retired").exists())

    def test_blockers(self):
        (self.repo / "g").write_text("new")
        self.assertIn("1 uncommitted/untracked file(s)", PA.retire_blockers(self.a, [self.a])[0])
        self.git("add", "g"); self.git("commit", "-qm", "g")
        self.assertIn("1 unpushed commit(s)", PA.retire_blockers(self.a, [self.a])[0])
        self.git("push", "-q", "origin", "HEAD")
        kid = row("%2", "working", parent_pane="%1")
        busy = dict(self.a, cat="parked", pr={"number": 7}, wait_items=[{"label": "PR #7"}])
        b = PA.retire_blockers(busy, [busy, kid])
        self.assertEqual(b, ["waiting on PR #7", "coordinates 1 live sub-agent(s): w2", "PR #7 is open"])
        self.assertEqual(PA.retire_blockers(row("%3", "working"), []), ["still working"])

    def test_refuses_without_force(self):
        (self.repo / "g").write_text("new")
        self.assertEqual(PA.retire("%1", rows=[self.a]), 1)
        self.assertEqual(self.closed, [])
        self.assertEqual(PA.retire("%1", force=True, rows=[self.a]), 0)
        self.assertEqual(self.closed, ["%1"])
        self.assertEqual(PA.retire("%9", rows=[self.a]), 2, "not an agent")


class GcDigestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = (PA.REGISTRY, PA.sh, PA.close_pane, PA.retire_blockers)
        PA.REGISTRY = Path(self.tmp.name)
        self.closed = []
        PA.close_pane = self.closed.append
        PA.sh = lambda *a, **k: "%1\t0\tS:1.1\tlive\n%2\t1\tS:2.1\tdead\n" if a[:2] == ("tmux", "list-panes") else ""

    def tearDown(self):
        (PA.REGISTRY, PA.sh, PA.close_pane, PA.retire_blockers) = self.saved
        self.tmp.cleanup()

    def test_gc_dry_run_then_apply(self):
        old = time.time() - 40 * 86400
        (PA.REGISTRY / "old.json").write_text(json.dumps({"seen": old}))
        (PA.REGISTRY / "old.ended").write_text("x")
        (PA.REGISTRY / "new.json").write_text(json.dumps({"seen": time.time()}))
        PA.gc(apply=False)
        self.assertEqual(self.closed, [])
        self.assertTrue((PA.REGISTRY / "old.json").exists())
        PA.gc(apply=True)
        self.assertEqual(self.closed, ["%2"])
        self.assertEqual(sorted(x.name for x in PA.REGISTRY.iterdir()), ["new.json"])

    def test_digest(self):
        PA.retire_blockers = lambda a, rows: [] if a["id"] == "%1" else ["dirty"]
        rows = [row("%1", "done", last="All merged."), row("%2", "needs", "error", why="429"), row("%3", "parked")]
        text, head = PA.digest(rows, resum=[{"key": "2026_abcdefgh", "sess": "S", "wname": "old", "seen": time.time()}])
        self.assertEqual(head, "3 agents: 1 need you, 1 done, 1 parked, 0 working; 1 safe to retire; 1 resumable")
        self.assertIn("## Needs you (1)\n- w2", text)
        self.assertIn("pi-agents retire %1", text)
        self.assertIn("pi-agents resume abcdefgh", text)
        self.assertTrue(PA.digest_actionable(head))
        self.assertFalse(PA.digest_actionable("2 agents: 0 need you, 0 done, 2 parked, 0 working; 0 safe to retire; 0 resumable"))


class PrJumpTest(unittest.TestCase):
    def test_ci_summary(self):
        run = lambda name, status="COMPLETED", concl="SUCCESS": {"__typename": "CheckRun", "name": name, "status": status, "conclusion": concl}
        self.assertEqual(PJ.ci_summary([]), "none")
        self.assertEqual(PJ.ci_summary([run("a"), run("b")]), "pass")
        self.assertEqual(PJ.ci_summary([run("a"), run("b", concl="FAILURE")]), "fail")
        self.assertEqual(PJ.ci_summary([run("a"), run("b", status="IN_PROGRESS", concl="")]), "pending")
        self.assertEqual(PJ.ci_summary([run("a", concl="CANCELLED"), run("a")]), "pass")
        self.assertEqual(PJ.ci_summary([{"__typename": "StatusContext", "context": "x", "state": "FAILURE"}]), "fail")

    def test_badges(self):
        self.assertEqual(PJ.pr_badges({"ci": "fail", "mergeable": "CONFLICTING"}), "✗ conflict")
        self.assertEqual(PJ.pr_badges({"ci": "pass", "review": "APPROVED"}), "✓ approved")
        self.assertEqual(PJ.pr_badges({"ci": "none"}), "")


if __name__ == "__main__":
    unittest.main()
