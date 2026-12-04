"""Unit tests for claude_sessions.py. Run: python3 -m unittest discover -s tests -v
Set CS_DIR to test a different copy of the module (default: ../files/bin)."""
import json, os, subprocess, sys, tempfile, time, unittest
sys.path.insert(0, os.environ.get("CS_DIR") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "files", "bin"))
import claude_sessions as cs

def line(**kw): return json.dumps(kw, separators=(",", ":")) + "\n"
def iso(t): return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(t))

def write_session(d, sid, branch, entries, mtime=None):
    p = os.path.join(d, sid + ".jsonl")
    with open(p, "w") as f:
        for e in entries: f.write(line(gitBranch=branch, **e) if "gitBranch" not in e else line(**e))
    if mtime: os.utime(p, (mtime, mtime))
    return p

def user(text, ts): return {"type": "user", "timestamp": iso(ts), "message": {"role": "user", "content": text}}
def edit(path, ts, tool="Edit"):
    return {"type": "assistant", "timestamp": iso(ts), "message": {"role": "assistant", "content": [
        {"type": "text", "text": "ok"}, {"type": "tool_use", "name": tool, "input": {"file_path": path}}]}}

class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        cs.CACHE_PATH = os.path.join(self.tmp, "cache", "idx.json")
        self.pdir = os.path.join(self.tmp, "proj"); os.makedirs(self.pdir)

class TestParse(Base):
    def test_fields(self):
        p = write_session(self.pdir, "s1", "main", [
            user("fix the login bug", 1000), edit("/r/a.py", 1100), edit("/r/a.py", 1150),
            edit("/r/b.py", 1200, "Write"), {"type": "assistant", "timestamp": iso(1250), "message": {"content": [
                {"type": "tool_use", "name": "Read", "input": {"file_path": "/r/readonly.py"}}]}},
            user("now add tests", 1300)])
        r = cs.parse_session(p)
        self.assertEqual(r["id"], "s1"); self.assertEqual(r["branches"], ["main"])
        self.assertEqual(r["files"], ["/r/a.py", "/r/b.py"])          # reads don't count, no duplicates
        self.assertEqual((r["first_prompt"], r["last_prompt"]), ("fix the login bug", "now add tests"))
        self.assertEqual(r["title"], "fix the login bug"); self.assertEqual(r["last_ts"], 1300)
    def test_branch_order_and_head(self):
        p = os.path.join(self.pdir, "s2.jsonl")
        open(p, "w").write("".join(line(type="user", gitBranch=b, message={"content": "x"}) for b in ["HEAD", "main", "dev", "main"]))
        self.assertEqual(cs.parse_session(p)["branches"], ["main", "dev"])
        open(p, "w").write(line(type="user", gitBranch="HEAD", message={"content": "x"}))
        self.assertEqual(cs.parse_session(p)["branches"], ["HEAD"])
    def test_sidechain_and_tool_results_ignored(self):
        p = write_session(self.pdir, "s3", "main", [
            {"type": "user", "isSidechain": True, "timestamp": iso(1), "message": {"content": "sub agent"}},
            {"type": "user", "timestamp": iso(2), "message": {"content": [{"type": "tool_result", "content": "big"}]}},
            user("<system-reminder>hidden</system-reminder>real prompt", 3)])
        r = cs.parse_session(p); self.assertEqual(r["first_prompt"], "real prompt")

    def test_rename_wins_over_ai_title_and_last_rename_wins(self):
        p = os.path.join(self.pdir, "r1.jsonl")
        open(p, "w").write(line(type="ai-title", aiTitle="Package.json line", gitBranch="main") +
                           line(type="custom-title", customTitle="first name", gitBranch="main") +
                           line(type="ai-title", aiTitle="Later AI title", gitBranch="main") +
                           line(type="custom-title", customTitle="update \"config\" file", gitBranch="main"))
        self.assertEqual(cs.parse_session(p)["title"], 'update "config" file')
        self.assertEqual(cs._fallback(p)["title"], 'update \\"config\\" file'.replace('\\"', '\\"'))  # fallback path still prefers the custom title
    def test_rename_invalidates_cache_and_old_cache_format_is_rebuilt(self):
        p = write_session(self.pdir, "n", "main", [{"type": "ai-title", "aiTitle": "Old"}, user("hi", 1)])
        self.assertEqual(cs.load_sessions(self.pdir)[0]["title"], "Old")
        time.sleep(0.01)
        with open(p, "a") as f: f.write(line(type="custom-title", customTitle="Renamed", gitBranch="main"))
        self.assertEqual(cs.load_sessions(self.pdir)[0]["title"], "Renamed")
        json.dump({p: {"mtime": os.stat(p).st_mtime, "size": os.stat(p).st_size, "rec": {"title": "stale"}}}, open(cs.CACHE_PATH, "w"))
        self.assertEqual(cs.load_sessions(self.pdir)[0]["title"], "Renamed")   # no _v -> cache ignored

class TestIndex(Base):
    def test_cache_hit_reparse_and_corruption(self):
        write_session(self.pdir, "a", "main", [user("one", 1)])
        calls = []; orig = cs.parse_session
        cs.parse_session = lambda p: (calls.append(p), orig(p))[1]
        try:
            cs.load_sessions(self.pdir); self.assertEqual(len(calls), 1)
            cs.load_sessions(self.pdir); self.assertEqual(len(calls), 1)       # served from cache
            time.sleep(0.01); write_session(self.pdir, "a", "main", [user("one", 1), user("two", 2)])
            r = cs.load_sessions(self.pdir); self.assertEqual(len(calls), 2); self.assertEqual(r[0]["last_prompt"], "two")
            open(cs.CACHE_PATH, "w").write("{not json")                       # corrupt cache is rebuilt
            r = cs.load_sessions(self.pdir); self.assertEqual(len(r), 1)
        finally: cs.parse_session = orig
    def test_broken_transcript_falls_back(self):
        write_session(self.pdir, "ok", "main", [user("fine", 1)])
        orig = cs.parse_session
        def boom(p):
            if p.endswith("ok.jsonl"): raise ValueError("bad")
            return orig(p)
        cs.parse_session = boom
        try:
            r = cs.load_sessions(self.pdir); self.assertEqual(r[0]["branches"], ["main"]); self.assertEqual(r[0]["files"], [])
        finally: cs.parse_session = orig
    def test_group_multi_branch_and_search(self):
        write_session(self.pdir, "m", "main", [user("login bug", 1), {"type": "user", "gitBranch": "dev", "timestamp": iso(2), "message": {"content": "later"}}, edit("/r/src/auth.py", 3)], mtime=2000)
        write_session(self.pdir, "d", "dev", [user("billing", 1)], mtime=3000)
        s = cs.load_sessions(self.pdir); g = cs.group_by_branch(s)
        self.assertEqual({x["id"] for x in g["main"]}, {"m"}); self.assertEqual([x["id"] for x in g["dev"]], ["d", "m"])
        self.assertEqual([x["id"] for x in cs.filter_sessions(g["dev"], "auth.py")], ["m"])      # by touched file
        self.assertEqual([x["id"] for x in cs.filter_sessions(g["dev"], "SRC/AUTH")], ["m"])
        self.assertEqual([x["id"] for x in cs.filter_sessions(g["dev"], "billing")], ["d"])
        self.assertEqual(cs.filter_sessions(g["dev"], "login billing"), [])                       # all words must match
        self.assertEqual([x["id"] for x in cs.filter_sessions(g["dev"], "bug later")], ["m"])     # first + last prompt

OFF = 1_700_000_000   # git rejects tiny epoch values, so all test times are offsets from here

class TestStaleness(Base):
    def git(self, *a, when=None):
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        if when: env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = "%d +0000" % (when + OFF)
        return subprocess.run(["git", "-C", self.repo] + list(a), env=env, check=True, capture_output=True, text=True).stdout
    def commit(self, name, content, when):
        with open(os.path.join(self.repo, name), "w") as f: f.write(content)
        self.git("add", "-A"); self.git("commit", "-qm", "c " + name, when=when)
    def setUp(self):
        super().setUp()
        self.repo = os.path.realpath(os.path.join(self.tmp, "repo")); os.makedirs(self.repo)
        self.git("init", "-q", "-b", "main")
        self.commit("a.py", "1", 1000); self.commit("b.py", "1", 1100)
        self.sess = {"id": "s", "branches": ["main"], "files": [self.repo + "/a.py"], "last_ts": OFF + 2000, "mtime": OFF + 2000}
    def st(self, **over): return cs.staleness(dict(self.sess, **over), "main", cwd=self.repo)
    def test_fresh(self):
        r = self.st(); self.assertEqual((r["status"], r["changed"], r["commits_since"]), ("fresh", [], 0))
    def test_other_file_changed_is_fresh_but_counts_commits(self):
        self.commit("b.py", "2", 3000); r = self.st()
        self.assertEqual((r["status"], r["changed"], r["commits_since"]), ("fresh", [], 1))
    def test_touched_file_changed(self):
        self.commit("a.py", "2", 3000); r = self.st()
        self.assertEqual((r["status"], r["changed"], r["commits_since"]), ("stale", ["a.py"], 1))
    def test_changes_before_session_end_ignored(self):
        self.commit("a.py", "2", 1500); self.assertEqual(self.st()["status"], "fresh")
    def test_uncommitted_change_on_checked_out_branch(self):
        open(os.path.join(self.repo, "a.py"), "w").write("dirty"); r = self.st()
        self.assertEqual((r["status"], r["changed"]), ("stale", ["a.py"]))
    def test_deleted_file(self):
        self.git("rm", "-q", "a.py"); self.git("commit", "-qm", "rm", when=3000); r = self.st()
        self.assertEqual((r["status"], r["changed"], r["deleted"]), ("stale", ["a.py"], ["a.py"]))
    def test_branch_mismatch(self):
        r = self.st(branches=["feature"]); self.assertEqual((r["status"], r["mismatch"], r["changed"]), ("stale", True, []))
    def test_no_files_edited(self):
        r = self.st(files=[], branches=["feature"]); self.assertEqual(r["status"], "none")
    def test_files_outside_repo_ignored(self):
        self.assertEqual(self.st(files=["/etc/hosts"])["status"], "none")
    def test_target_branch_missing(self):
        r = cs.staleness(self.sess, "nope", cwd=self.repo); self.assertEqual(r["status"], "unknown"); self.assertIn("not found", r["note"])
    def test_not_a_repo(self):
        r = cs.staleness(self.sess, "main", cwd=tempfile.mkdtemp()); self.assertEqual(r["status"], "unknown"); self.assertIn("not a git", r["note"])
    def test_rewritten_history_counts_as_commits_since(self):
        self.git("commit", "-q", "--amend", "--no-edit", "--date", "%d +0000" % (OFF + 3000), when=3000)  # b.py's commit gets a later date
        r = self.st(); self.assertEqual((r["status"], r["commits_since"]), ("fresh", 1))
    def test_strip_text(self):
        self.commit("a.py", "2", 3000); t = cs.strip_text(self.sess, self.st(), "main")
        self.assertIn("1 file", t); self.assertIn("1 commit since", t); self.assertIn("stale: a.py", t)

class TestHandoff(unittest.TestCase):
    def mk(self, i, ts, files, branches=("main",)):
        return {"id": "s%d" % i, "title": "Task %d" % i, "branches": list(branches), "files": files, "last_ts": ts, "mtime": ts}
    def fresh(self, n): return {"status": "fresh", "files": n, "changed": [], "deleted": [], "commits_since": 0, "mismatch": False, "note": ""}
    def test_structure_shared_files_and_staleness(self):
        a, b = self.mk(1, 1000, ["/r/x.py", "/r/y.py"]), self.mk(2, 2000, ["/r/x.py"], ("dev",))
        stale = {"s1": dict(self.fresh(2), status="stale", changed=["x.py"], commits_since=3),
                 "s2": dict(self.fresh(1), status="stale", mismatch=True, commits_since=1)}
        md = cs.build_handoff([b, a], "main", {"s1": "goal one", "s2": "goal two"}, stale)
        self.assertLess(md.index("Task 1"), md.index("Task 2"))                  # oldest first
        self.assertIn("may be stale", md); self.assertIn("Re-read first: `x.py`", md)
        self.assertIn("`/r/x.py` (sessions 1, 2)", md); self.assertIn("`/r/y.py` (session 1)", md)
        self.assertIn("ran on `dev`, not `main`", md); self.assertIn("goal one", md)
    def test_paths_relative_to_root(self):
        md = cs.build_handoff([self.mk(1, 1000, ["/r/src/x.py"])], "main", {"s1": "n"}, {"s1": self.fresh(1)}, root="/r")
        self.assertIn("- `src/x.py`", md)
    def test_all_fresh_has_no_warning(self):
        md = cs.build_handoff([self.mk(1, 1000, ["/r/x.py"])], "main", {"s1": "n"}, {"s1": self.fresh(1)})
        self.assertNotIn("may be stale", md); self.assertIn("none of its edited files changed", md)
    def test_no_files(self):
        s = {"status": "none", "files": 0, "changed": [], "deleted": [], "commits_since": None, "mismatch": False, "note": "no files edited, nothing to go stale"}
        md = cs.build_handoff([self.mk(1, 1000, [])], "main", {}, {"s1": s})
        self.assertIn("nothing to go stale", md); self.assertIn("no narrative available", md); self.assertIn("- none", md)
    def test_word_cap_shrinks_oldest_first(self):
        s = [self.mk(i, 1000 * i, ["/r/f%d.py" % i]) for i in (1, 2, 3)]
        nar = {x["id"]: " ".join("w%d_%d" % (i, j) for j in range(300)) for i, x in enumerate(s, 1)}
        md = cs.build_handoff(s, "main", nar, {x["id"]: self.fresh(1) for x in s}, cap=800)
        self.assertLessEqual(len(md.split()), 800)
        n = lambda i: sum(1 for t in md.split() if t.startswith("w%d_" % i))
        self.assertLess(n(1), n(3)); self.assertEqual(n(3), 300)                  # newest kept whole
        self.assertGreaterEqual(n(1), 40)
    def test_floor_respected_when_cap_impossible(self):
        s = [self.mk(i, 1000 * i, []) for i in (1, 2)]
        nar = {x["id"]: " ".join(["w"] * 200) for x in s}
        md = cs.build_handoff(s, "main", nar, {x["id"]: dict(self.fresh(0), status="none", note="n") for x in s}, cap=50)
        self.assertGreaterEqual(md.count("w "), 1)   # terminates, keeps something

if __name__ == "__main__": unittest.main()
