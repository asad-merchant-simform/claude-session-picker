#!/usr/bin/env python3
"""claude-session-report.py [--target BRANCH] SESSION_ID[,SESSION_ID...] ...

Builds ONE handoff document for the given sessions and prints the path of the file.
Facts (branches, dates, files touched, staleness against BRANCH) are extracted locally;
only a short narrative per session is written by `claude -p` (cached per session).
BRANCH defaults to the currently checked-out branch.
"""
import concurrent.futures
import hashlib
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import claude_sessions as cs

REPORTS = os.path.expanduser("~/.claude/reports")
NARRATIVE_WORDS = 250
PROMPT = ("Write a concise narrative of the coding session transcript on stdin, for handing off to a new "
          "session. Sections: Goal, Key decisions, Open items/next steps. Do NOT list changed files "
          "(they are provided separately). Markdown, under %d words." % NARRATIVE_WORDS)


def digest(src):
    import json
    parts = []
    with open(src, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try: e = json.loads(line)
            except ValueError: continue
            t = e.get("type")
            if t not in ("user", "assistant") or e.get("isSidechain"): continue
            c = (e.get("message") or {}).get("content")
            if isinstance(c, list):
                txt = " ".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text")
                tools = [b.get("name") for b in c if isinstance(b, dict) and b.get("type") == "tool_use"]
                if tools: txt += " [tools: %s]" % ", ".join(tools)
            else:
                txt = c or ""
            txt = re.sub(r"<system-reminder>.*?</system-reminder>", "", txt, flags=re.S).strip()
            if txt: parts.append("%s: %s" % (t.upper(), txt[:1500]))
    d = "\n\n".join(parts)
    if len(d) > 60000:
        d = d[:30000] + "\n\n[... middle omitted ...]\n\n" + d[-30000:]
    return d


def narrative(sid, src):
    """AI-written narrative, cached until the transcript changes."""
    out = os.path.join(REPORTS, sid + ".narrative.md")
    if os.path.exists(out) and os.path.getmtime(out) > os.path.getmtime(src):
        return open(out, encoding="utf-8").read()
    d = digest(src)
    try:
        r = subprocess.run(["claude", "-p", "--model", "sonnet", PROMPT], input=d, capture_output=True,
                           text=True, timeout=300)
        body = r.stdout.strip()
        if r.returncode != 0 or not body: raise RuntimeError(r.stderr[:200])
    except Exception as ex:
        print("narrative generation failed for %s (%s); using raw digest" % (sid, ex), file=sys.stderr)
        return "(Raw excerpt, AI summary failed)\n\n" + d[-1500:]     # not cached, so it is retried next time
    open(out, "w", encoding="utf-8").write(body + "\n")
    return body


def main(argv):
    target, ids, i = None, [], 0
    while i < len(argv):
        if argv[i] == "--target" and i + 1 < len(argv): target = argv[i + 1]; i += 2
        else: ids += [x for x in argv[i].split(",") if x]; i += 1
    if not ids:
        print(__doc__, file=sys.stderr); return 2
    os.makedirs(REPORTS, exist_ok=True)
    if not target:
        r = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True)
        target = r.stdout.strip() or "HEAD"
    pdir = cs.project_dir()
    by_id = {s["id"]: s for s in cs.load_sessions(pdir)}
    sessions = [by_id[x] for x in ids if x in by_id]
    for x in ids:
        if x not in by_id: print("session %s not found, skipped" % x, file=sys.stderr)
    if not sessions: return 1
    stale = {}
    for s in sessions:
        try: stale[s["id"]] = cs.staleness(s, target)
        except Exception as ex:
            stale[s["id"]] = {"status": "unknown", "files": len(s["files"]), "changed": [], "deleted": [],
                              "commits_since": None, "mismatch": False, "note": "staleness check failed: %s" % ex}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futs = {s["id"]: pool.submit(narrative, s["id"], os.path.join(pdir, s["id"] + ".jsonl")) for s in sessions}
        nar = {k: f.result() for k, f in futs.items()}
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    md = cs.build_handoff(sessions, target, nar, stale, root=top.stdout.strip() or None)
    key = hashlib.sha1((target + "|" + ",".join(sorted(ids))).encode()).hexdigest()[:10]
    out = os.path.join(REPORTS, "handoff-%s.md" % key)
    open(out, "w", encoding="utf-8").write(md)
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
