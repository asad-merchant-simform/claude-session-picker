"""Shared logic for the branch-aware `claude -r` picker and the handoff report.

Everything here is deterministic (no model calls): transcript parsing, a rebuildable
search index, branch-per-session grouping, staleness checks against git, and the
handoff document builder. Standard library only.
"""
import datetime
import json
import os
import re
import subprocess
import time

CACHE_PATH = os.path.expanduser("~/.claude/cache/session-index.json")
EDIT_TOOLS = ("Edit", "Write", "NotebookEdit", "MultiEdit")

_BR = re.compile(r'"gitBranch":"([^"]*)"')
_TS = re.compile(r'"timestamp":"([^"]*)"')
_TITLE = re.compile(r'"aiTitle":"((?:[^"\\]|\\.)*)"')
_CUSTOM = re.compile(r'"customTitle":"((?:[^"\\]|\\.)*)"')   # written by /rename; wins over the AI title
CACHE_VERSION = 2


# --------------------------------------------------------------------------- transcripts

def project_dir(cwd=None):
    return os.path.expanduser("~/.claude/projects/" + re.sub(r"[^A-Za-z0-9]", "-", cwd or os.getcwd()))


def _distinct_branches(found):
    seq = []
    for b in found:
        if b and b not in seq:
            seq.append(b)
    real = [b for b in seq if b != "HEAD"]      # detached HEAD only counts when it is the sole branch
    return real or seq


def _epoch(ts):
    try:
        return datetime.datetime.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S").replace(
            tzinfo=datetime.timezone.utc).timestamp()
    except ValueError:
        return 0.0


def _clean_prompt(text):
    text = re.sub(r"<system-reminder>.*?</system-reminder>", "", text, flags=re.S)
    text = re.sub(r"<[^>]+>", "", text)
    return " ".join(text.split())[:300]


def _user_text(entry):
    m = entry.get("message")
    c = m.get("content") if isinstance(m, dict) else None
    if isinstance(c, str):
        return _clean_prompt(c)
    if isinstance(c, list):
        return _clean_prompt(" ".join(b.get("text", "") for b in c
                                      if isinstance(b, dict) and b.get("type") == "text"))
    return ""


def parse_session(path):
    """Parse one transcript into a plain dict (JSON-serialisable, safe to cache)."""
    with open(path, encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    titles = _CUSTOM.findall(text) or _TITLE.findall(text)    # a renamed session keeps its own name
    title = ""
    if titles:
        try: title = json.loads('"%s"' % titles[-1])
        except ValueError: title = titles[-1]
    stamps = [_epoch(t) for t in _TS.findall(text)]
    prompts, files = [], []
    for line in text.split("\n"):
        if '"type":"user"' in line:
            if '"isSidechain":true' in line or '"isMeta":true' in line:
                continue
            try: e = json.loads(line)
            except ValueError: continue
            t = _user_text(e)
            if t and not t.startswith("[Request interrupted"):
                prompts.append(t)
        elif '"tool_use"' in line and any('"name":"%s"' % t in line for t in EDIT_TOOLS):
            try: e = json.loads(line)
            except ValueError: continue
            m = e.get("message")
            for b in (m.get("content") if isinstance(m, dict) and isinstance(m.get("content"), list) else []):
                if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") in EDIT_TOOLS:
                    inp = b.get("input") or {}
                    f = inp.get("file_path") or inp.get("notebook_path")
                    if f and f not in files:
                        files.append(f)
    if not title and prompts:
        title = prompts[0][:80]
    return {"id": os.path.basename(path)[:-6], "title": title or "(untitled)",
            "branches": _distinct_branches(_BR.findall(text)),
            "first_prompt": prompts[0] if prompts else "", "last_prompt": prompts[-1] if prompts else "",
            "files": files, "last_ts": max(stamps) if stamps else 0.0}


def _fallback(path):
    """Title-only record used when a transcript cannot be parsed."""
    rec = {"id": os.path.basename(path)[:-6], "title": "(untitled)", "branches": [], "first_prompt": "",
           "last_prompt": "", "files": [], "last_ts": 0.0}
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
        rec["branches"] = _distinct_branches(_BR.findall(text))
        t = _CUSTOM.findall(text) or _TITLE.findall(text)
        if t: rec["title"] = t[-1]
    except OSError:
        pass
    return rec


def _read_cache():
    try:
        with open(CACHE_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict) or data.pop("_v", None) != CACHE_VERSION:
            return {}                                   # older/unknown format: rebuild
        return data
    except (OSError, ValueError):
        return {}


def _write_cache(cache):
    try:
        os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
        tmp = CACHE_PATH + ".tmp%d" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(dict(cache, _v=CACHE_VERSION), fh)
        os.replace(tmp, CACHE_PATH)
    except OSError:
        pass                                       # the cache is optional


def _haystack(rec):
    parts = [rec["title"], rec["first_prompt"], rec["last_prompt"]]
    for f in rec["files"]:
        parts += [f, os.path.basename(f)]
    return "\n".join(parts).lower()


def load_sessions(pdir):
    """All sessions of a project directory, using (and refreshing) the rebuildable cache."""
    cache = _read_cache()
    prefix = pdir.rstrip(os.sep) + os.sep
    fresh, out, dirty = {}, [], False
    for name in os.listdir(pdir):
        if not name.endswith(".jsonl"):
            continue
        path = os.path.join(pdir, name)
        try: st = os.stat(path)
        except OSError: continue
        hit = cache.get(path)
        if hit and hit.get("mtime") == st.st_mtime and hit.get("size") == st.st_size:
            rec = hit["rec"]
        else:
            try: rec = parse_session(path)
            except Exception:
                rec = _fallback(path)
            dirty = True
        fresh[path] = {"mtime": st.st_mtime, "size": st.st_size, "rec": rec}
        rec = dict(rec, mtime=st.st_mtime)
        rec["hay"] = _haystack(rec)
        out.append(rec)
    kept = {k: v for k, v in cache.items() if not k.startswith(prefix)}
    if dirty or len(cache) != len(kept) + len(fresh):
        kept.update(fresh)
        _write_cache(kept)
    return out


def group_by_branch(sessions):
    """branch -> sessions (newest first). A session is listed under every branch it ran on."""
    groups = {}
    for s in sessions:
        for b in s["branches"]:
            groups.setdefault(b, []).append(s)
    for v in groups.values():
        v.sort(key=lambda s: -s["mtime"])
    return groups


def filter_sessions(items, query):
    """Every whitespace-separated word must appear in title, prompts or touched files."""
    words = query.lower().split()
    return [s for s in items if all(w in s["hay"] for w in words)]


# --------------------------------------------------------------------------- git / staleness

def _git(args, cwd=None):
    try:
        r = subprocess.run(["git"] + args, cwd=cwd, capture_output=True, text=True)
    except OSError:
        return None
    return r.stdout if r.returncode == 0 else None


def _iso(ts):
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def staleness(sess, target, cwd=None):
    """Compare what a session edited with what changed on `target` since the session ended.

    status: "fresh" | "stale" | "none" (no files edited) | "unknown" (could not check).
    Never raises; problems become a note.
    """
    res = {"status": "unknown", "files": 0, "changed": [], "deleted": [], "commits_since": None,
           "mismatch": False, "note": ""}
    root = _git(["rev-parse", "--show-toplevel"], cwd)
    if root is None:
        res["note"] = "not a git repository, staleness not checked"
        return res
    root = os.path.realpath(root.strip())
    rel = sorted({os.path.relpath(os.path.realpath(f), root) for f in sess["files"]
                  if os.path.realpath(f).startswith(root + os.sep)})
    res["files"] = len(rel)
    if _git(["rev-parse", "--verify", "--quiet", target + "^{commit}"], cwd) is None:
        res["note"] = "branch %s not found locally, staleness not checked" % target
        return res
    if not rel:
        res["status"] = "none"
        res["note"] = "no files edited, nothing to go stale"
        return res
    res["mismatch"] = bool(sess["branches"]) and target not in sess["branches"]
    ts = sess.get("last_ts") or sess.get("mtime") or time.time()
    base = (_git(["rev-list", "-1", "--before=" + _iso(ts), target], cwd) or "").strip()
    changed = set()
    if base:
        n = _git(["rev-list", "--count", base + ".." + target], cwd)
        res["commits_since"] = int(n) if n and n.strip().isdigit() else None
        changed |= set((_git(["diff", "--name-only", base, target], cwd) or "").split("\n")) & set(rel)
    else:
        n = _git(["rev-list", "--count", target], cwd)
        res["commits_since"] = int(n) if n and n.strip().isdigit() else None
        res["note"] = "branch had no commits before the session ran"
    here = (_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd) or "").strip()
    if here == target:                              # uncommitted edits only exist on the checked-out branch
        for line in (_git(["status", "--porcelain"], cwd) or "").split("\n"):
            if len(line) > 3:
                changed.add(line[3:].split(" -> ")[-1].strip('"'))
        changed &= set(rel)
    res["changed"] = sorted(changed)
    res["deleted"] = [f for f in res["changed"] if _git(["cat-file", "-e", target + ":" + f], cwd) is None
                      and not os.path.exists(os.path.join(root, f))]
    if res["changed"] or res["mismatch"]:
        res["status"] = "stale"
    elif base:
        res["status"] = "fresh"
    return res


def strip_text(sess, st, target):
    """One-line summary for the picker's detail strip."""
    if st["status"] == "unknown":
        return st["note"]
    if st["status"] == "none":
        return "no files edited, nothing to go stale"
    bits = ["%d file%s" % (st["files"], "" if st["files"] == 1 else "s")]
    if st["commits_since"] is not None:
        bits.append("%d commit%s since" % (st["commits_since"], "" if st["commits_since"] == 1 else "s"))
    if st["changed"]:
        shown = [os.path.basename(f) + (" (deleted)" if f in st["deleted"] else "") for f in st["changed"][:3]]
        more = len(st["changed"]) - 3
        bits.append("⚠ stale: " + ", ".join(shown) + (" +%d" % more if more > 0 else ""))
    elif st["mismatch"]:
        bits.append("⚠ ran on %s" % ", ".join(sess["branches"]))
    else:
        bits.append("✓ touched files unchanged")
    also = [b for b in sess["branches"] if b != target]
    if also:
        bits.append("also on " + ", ".join(also))
    return " · ".join(bits)


# --------------------------------------------------------------------------- handoff document

def _words(text):
    return len(text.split())


def _truncate_words(text, n):
    if n <= 0:
        return ""
    last = None
    for i, m in enumerate(re.finditer(r"\S+", text)):
        if i == n:
            return text[:last].rstrip() + "…"   # attached to the last word so it adds no word
        last = m.end()
    return text


def _when(ts):
    return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts else "unknown date"


def build_handoff(sessions, target, narratives, stale, cap=800, floor=40, max_files=30, root=None):
    """Markdown handoff: locally extracted facts first, then (budgeted) narratives.

    sessions: list of session dicts; narratives: id -> text; stale: id -> staleness() result.
    Over the word cap, the oldest narrative is shortened first (never below `floor` words).
    root: git root; file paths under it are shown relative to it.
    """
    order = sorted(sessions, key=lambda s: s.get("last_ts") or s.get("mtime") or 0)   # oldest first
    num = {s["id"]: i + 1 for i, s in enumerate(order)}
    lines = ["## Handoff context (target branch: `%s`)" % target, "", "### Sources"]
    for s in order:
        st = stale[s["id"]]
        br = ", ".join("`%s`" % b for b in s["branches"]) or "unknown branch"
        edited = "no files edited" if st["status"] == "none" else "edited %d file%s" % (
            st["files"], "" if st["files"] == 1 else "s")
        lines.append("%d. %s — ran on %s; last active %s; %s" % (
            num[s["id"]], s["title"], br, _when(s.get("last_ts") or s.get("mtime")), edited))
    lines += ["", "### Staleness check"]
    per, any_stale, changed_all = [], False, []
    for s in order:
        st = stale[s["id"]]
        n = num[s["id"]]
        if st["status"] == "stale":
            any_stale = True
            why = []
            if st["changed"]:
                why.append("changed since: " + ", ".join(
                    "`%s`%s" % (f, " (deleted or moved)" if f in st["deleted"] else "") for f in st["changed"]))
            if st["mismatch"]:
                why.append("it ran on %s, not `%s`" % (", ".join("`%s`" % b for b in s["branches"]), target))
            if st["commits_since"]:
                why.append("%d commit%s on `%s` since" % (st["commits_since"], "" if st["commits_since"] == 1 else "s", target))
            per.append("- \u26a0 Session %d: %s" % (n, "; ".join(why)))
            changed_all += [f for f in st["changed"] if f not in changed_all]
        elif st["status"] in ("unknown", "none"):
            per.append("- Session %d: %s" % (n, st["note"] or st["status"]))
        else:
            c = st["commits_since"]
            per.append("- Session %d: none of its edited files changed since (%s commit%s on `%s` since)" % (
                n, "?" if c is None else c, "" if c == 1 else "s", target))
    if any_stale:
        lines += ["Parts of this context may be stale. Before relying on line numbers, file contents or "
                  "code state from these sessions, re-read the files listed below.", ""]
    lines += per
    if changed_all:
        lines += ["", "Re-read first: " + ", ".join("`%s`" % f for f in changed_all)]
    # files union, shared files flagged
    def shown(f):
        if root and os.path.realpath(f).startswith(os.path.realpath(root) + os.sep):
            return os.path.relpath(os.path.realpath(f), os.path.realpath(root))
        return f
    owners = {}
    for s in order:
        for f in s["files"]:
            owners.setdefault(shown(f), []).append(num[s["id"]])
    lines += ["", "### Files touched"]
    if not owners:
        lines.append("- none")
    else:
        items = sorted(owners.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        for f, ids in items[:max_files]:
            lines.append("- `%s`%s" % (f, " (session%s %s)" % ("s" if len(ids) > 1 else "", ", ".join(map(str, ids)))
                                         if len(sessions) > 1 else ""))
        if len(items) > max_files:
            lines.append("- … and %d more" % (len(items) - max_files))
    facts = "\n".join(lines)
    # narratives, shrunk oldest-first to fit the budget
    texts = {s["id"]: (narratives.get(s["id"]) or "(no narrative available)").strip() for s in order}
    overhead = 2 + sum(_words("#### Session %d: %s" % (num[s["id"]], s["title"])) for s in order)
    budget = cap - _words(facts) - overhead
    while sum(_words(t) for t in texts.values()) > budget:
        victim = next((s["id"] for s in order if _words(texts[s["id"]]) > floor), None)
        if victim is None:
            break
        over = sum(_words(t) for t in texts.values()) - budget
        texts[victim] = _truncate_words(texts[victim], max(floor, _words(texts[victim]) - over))
    out = [facts, "", "### Narrative"]
    for s in order:
        out += ["", "#### Session %d: %s" % (num[s["id"]], s["title"]), texts[s["id"]]]
    return "\n".join(out) + "\n"
