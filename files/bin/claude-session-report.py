#!/usr/bin/env python3
"""claude-session-report.py <session-id> -> prints path of report file (generates via `claude -p`)."""
import json, os, re, subprocess, sys
sid = sys.argv[1]
pdir = os.path.expanduser("~/.claude/projects/" + re.sub(r"[^A-Za-z0-9]", "-", os.getcwd()))
src = os.path.join(pdir, sid + ".jsonl")
outdir = os.path.expanduser("~/.claude/reports"); os.makedirs(outdir, exist_ok=True)
out = os.path.join(outdir, sid + ".md")
if os.path.exists(out) and os.path.getmtime(out) > os.path.getmtime(src):
    print(out); sys.exit(0)
parts = []
for line in open(src, encoding="utf-8", errors="replace"):
    try: e = json.loads(line)
    except Exception: continue
    t = e.get("type")
    if t not in ("user", "assistant") or e.get("isSidechain"): continue
    c = e.get("message", {}).get("content")
    if isinstance(c, list):
        txt = " ".join(b.get("text", "") for b in c if b.get("type") == "text")
        tools = [b.get("name") for b in c if b.get("type") == "tool_use"]
        if tools: txt += " [tools: %s]" % ", ".join(tools)
    else:
        txt = c or ""
    txt = re.sub(r"<system-reminder>.*?</system-reminder>", "", txt, flags=re.S).strip()
    if txt: parts.append("%s: %s" % (t.upper(), txt[:1500]))
digest = "\n\n".join(parts)
if len(digest) > 60000:
    digest = digest[:30000] + "\n\n[... middle omitted ...]\n\n" + digest[-30000:]
prompt = ("Write a concise report of the coding session transcript on stdin, for handing off to a new session. "
          "Sections: Goal, Key decisions, Files changed/created, Current state, Open items/next steps. Markdown, under 400 words.")
try:
    r = subprocess.run(["claude", "-p", "--model", "sonnet", prompt], input=digest, capture_output=True, text=True, timeout=300)
    body = r.stdout.strip()
    if r.returncode != 0 or not body: raise RuntimeError(r.stderr[:200])
except Exception as ex:
    print("report generation failed (%s); using raw digest" % ex, file=sys.stderr)
    body = "(Raw digest, AI summary failed)\n\n" + digest[-20000:]
open(out, "w").write(body + "\n")
print(out)
