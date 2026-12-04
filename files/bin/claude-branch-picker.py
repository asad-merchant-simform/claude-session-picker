#!/usr/bin/env python3
"""Two-pane (branches | sessions) picker for `claude -r`.
Usage: claude-branch-picker.py <result-file>
Writes the chosen session id (or NEW) to <result-file>.
Exit codes: 0 chosen, 1 cancelled, 2 not a git repo / nothing to show."""
import curses, json, os, re, subprocess, sys, time

def current_branch():
    try:
        out = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"],
                             capture_output=True, text=True, check=True).stdout.strip()
        return out
    except Exception:
        return None

def scan(pdir):
    br_re = re.compile(r'"gitBranch":"([^"]*)"')
    ti_re = re.compile(r'"aiTitle":"((?:[^"\\]|\\.)*)"')
    groups = {}
    for name in os.listdir(pdir):
        if not name.endswith(".jsonl"):
            continue
        path = os.path.join(pdir, name)
        try:
            text = open(path, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        b = br_re.findall(text)
        if not b:
            continue
        titles = ti_re.findall(text)
        title = ""
        if titles:
            try: title = json.loads('"%s"' % titles[-1])
            except Exception: title = titles[-1]
        else:
            for line in text.split("\n"):
                if '"type":"user"' in line:
                    try:
                        c = json.loads(line)["message"]["content"]
                        if isinstance(c, str):
                            title = re.sub(r"<[^>]+>", "", c).strip().replace("\n", " ")
                            if title: break
                    except Exception: pass
        groups.setdefault(b[-1], []).append(
            {"id": name[:-6], "title": title or "(untitled)", "mtime": os.path.getmtime(path)})
    for v in groups.values():
        v.sort(key=lambda s: -s["mtime"])
    return groups

def ago(t):
    d = int(time.time() - t)
    for n, u in ((86400, "d"), (3600, "h"), (60, "m")):
        if d >= n: return "%d%s ago" % (d // n, u)
    return "just now"

def ui(stdscr, groups, cur, result):
    curses.curs_set(0)
    # Mouse is parsed by hand (see read_mouse): ncurses drops motion events that have
    # no button held, which are needed for hover. 1003 = all motion, 1006 = SGR format.
    stdscr.keypad(False)   # otherwise ncurses swallows mouse reports; arrows decoded in read_escape
    sys.stdout.write("\033[?1003h\033[?1006h"); sys.stdout.flush()
    try:
        return _ui(stdscr, groups, cur, result)
    finally:
        # restore tracking mode and the default pointer shape
        sys.stdout.write("\033[?1006l\033[?1003l\033]22;default\033\\"); sys.stdout.flush()

ARROWS = {ord("A"): curses.KEY_UP, ord("B"): curses.KEY_DOWN, ord("C"): curses.KEY_RIGHT, ord("D"): curses.KEY_LEFT}

def read_escape(stdscr):
    """Called after getch() returned ESC (keypad is off, so we decode escape sequences ourselves).
    Returns ("mouse", button, x, y, released), ("key", curses.KEY_*) for an arrow key,
    or None for a plain Escape press / unknown sequence."""
    stdscr.timeout(30)
    try:
        c = stdscr.getch()
        if c not in (ord("["), ord("O")): return None
        c2 = stdscr.getch()
        if c2 in ARROWS: return ("key", ARROWS[c2])
        if c != ord("[") or c2 != ord("<"): return None
        buf = ""
        while True:
            ch = stdscr.getch()
            if ch == -1: return None
            if ch in (ord("M"), ord("m")):
                bt, x, y = (int(v) for v in buf.split(";"))
                return ("mouse", bt, x - 1, y - 1, ch == ord("m"))
            buf += chr(ch)
    except ValueError:
        return None
    finally:
        stdscr.timeout(-1)

_shape = ["default"]
def set_pointer(name):
    """Change the mouse pointer via OSC 22 (xterm, kitty, foot, WezTerm, Ghostty...).
    Terminals without support ignore it."""
    if _shape[0] != name:
        _shape[0] = name
        sys.stdout.write("\033]22;%s\033\\" % name); sys.stdout.flush()

def filter_sessions(items, query):
    """Case-insensitive match on the title; every whitespace-separated word must appear."""
    words = query.lower().split()
    return [x for x in items if all(wd in x["title"].lower() for wd in words)]

def clamp_offset(off, i, cap, n):
    """Scroll offset that keeps row i inside a window of cap rows over n rows."""
    if cap < 1: return 0
    if i < off: off = i
    if i >= off + cap: off = i - cap + 1
    return max(0, min(off, max(0, n - cap)))

def _ui(stdscr, groups, cur, result):
    names = sorted(groups, key=lambda n: (n != cur, n))
    if cur not in groups:
        names.insert(0, cur)
    bi = si = 0
    bo = so = 0              # scroll offsets of the branches / sessions panes
    focus = 0
    src = []
    queries = {}             # search text per branch: search only ever applies to its own branch
    searching = False
    view_key = None
    lw_pref = None   # user-chosen width of the branches pane (None = automatic)
    dragging = False
    hover = False
    def newres(b):
        return "NEWREPORT:%s:%s" % (b, ",".join(x["id"] for x in src)) if src else "NEW:" + b
    while True:
        stdscr.erase()
        h, w = stdscr.getmaxyx()
        lw = max(20, min(36, w // 3)) if lw_pref is None else lw_pref
        lw = max(10, min(lw, w - 15))
        cur_b = names[bi]
        q = queries.get(cur_b, "")
        total = groups.get(cur_b, [])
        matches = filter_sessions(total, q)
        sess = [{"id": "", "title": "+ New session on " + cur_b, "mtime": None}] + matches
        if view_key != (cur_b, q):
            view_key = (cur_b, q); so = 0
        si = min(si, len(sess) - 1)
        cap_b, cap_s = max(1, h - 3), max(1, h - 4)
        bo = clamp_offset(bo, bi, cap_b, len(names))
        so = clamp_offset(so, si, cap_s, len(sess))
        def cues(off, cap, n):
            return ("↑%d " % off if off > 0 else "") + ("↓%d" % (n - off - cap) if n - off - cap > 0 else "")
        stdscr.addstr(0, 0, ("Branches " + cues(bo, cap_b, len(names)))[:lw - 1], curses.A_BOLD)
        title = "Sessions on %s (%d/%d%s) %s" % (cur_b, si, len(matches), " of %d" % len(total) if q else "",
                                                 cues(so, cap_s, len(sess)))
        stdscr.addstr(0, lw + 1, title[:w - lw - 2], curses.A_BOLD)
        for r in range(1, h - 1):
            stdscr.addch(r, lw, curses.ACS_VLINE, curses.A_REVERSE if (dragging or hover) else 0)
        if searching: bar, battr = "Search: " + q + "▏", curses.A_BOLD | curses.A_UNDERLINE
        elif q: bar, battr = "Search: " + q + "   (/ to edit)", curses.A_BOLD
        else: bar, battr = "/ to search sessions on " + cur_b, curses.A_DIM
        stdscr.addstr(1, lw + 1, bar[:w - lw - 2], battr)
        for i in range(bo, min(len(names), bo + cap_b)):
            n = names[i]
            label = ("%s%s (%d)" % ("* " if n == cur else "  ", n, len(groups.get(n, []))))[:lw - 1]
            stdscr.addstr(i - bo + 1, 0, label, curses.A_REVERSE if i == bi and focus == 0 else
                          (curses.A_BOLD if i == bi else 0))
        for i in range(so, min(len(sess), so + cap_s)):
            s = sess[i]
            label = (s["title"] + (" [with %d report%s]" % (len(src), "s" if len(src) > 1 else "") if src else "") if s["mtime"] is None else "%-10s %s%s" % (ago(s["mtime"]), "★ " if any(x["id"] == s["id"] for x in src) else "", s["title"]))[:w - lw - 2]
            stdscr.addstr(i - so + 2, lw + 1, label, curses.A_REVERSE if i == si and focus == 1 and not searching else 0)
        if q and not matches and h > 5:
            stdscr.addstr(3, lw + 1, ('No sessions match "%s"' % q)[:w - lw - 2], curses.A_DIM)
        if src and h > 4:
            stdscr.addstr(h - 2, 0, ("report sources (%d): " % len(src) + " | ".join(x["title"] for x in src))[:w - 1], curses.A_BOLD)
        hint = ("type to filter  Enter/↓ results  Esc clear" if searching else
                "/ search  ↑↓ move  →/Tab sessions  ← branches  Enter resume/new  n new  r mark for report  q quit  drag divider/[ ] resize")
        stdscr.addstr(h - 1, 0, hint[:w - 1], curses.A_DIM)
        try: ch = stdscr.get_wch()
        except curses.error: continue
        k = ord(ch) if isinstance(ch, str) else ch
        if k == 27:
            ev = read_escape(stdscr)
            if ev is None:                    # plain Esc
                if searching:
                    queries[cur_b] = ""; searching = False; si = 0; continue
                return 1
            if ev[0] == "key":
                k = ev[1]                     # arrow key: falls through to the key handlers below
            else:
                _, mb, mx, my, released = ev
                hover = abs(mx - lw) <= 1 and 0 < my < h - 1
                if released:
                    dragging = False
                elif mb & 64:
                    pass                      # wheel: ignored
                elif (mb & 3) == 0 and not mb & 32:
                    if hover: dragging = True            # left press on the divider
                    elif my == 1 and mx > lw: searching, focus = True, 1   # click on the search bar
                if dragging:
                    lw_pref = mx
                set_pointer("ew-resize" if (hover or dragging) else "default")
                continue
        if searching:
            if k in (10, 13, curses.KEY_ENTER, curses.KEY_DOWN):
                searching, focus = False, 1
                si = 1 if matches else 0
            elif k in (127, 8, curses.KEY_BACKSPACE):
                queries[cur_b] = q[:-1]
                si = 1 if filter_sessions(total, q[:-1]) else 0
            elif isinstance(ch, str) and ch.isprintable():
                queries[cur_b] = q + ch
                si = 1 if filter_sessions(total, q + ch) else 0
            continue
        if k == ord("/"): searching, focus = True, 1; continue
        if k == ord("["): lw_pref = lw - 2; continue
        if k == ord("]"): lw_pref = lw + 2; continue
        if k == ord("q"): return 1
        if k == ord("n"):
            open(result, "w").write(newres(cur_b)); return 0
        if k == ord("r") and focus == 1 and sess[si]["mtime"] is not None:
            cur_s = sess[si]
            src = [x for x in src if x["id"] != cur_s["id"]] if any(x["id"] == cur_s["id"] for x in src) else src + [cur_s]
            continue
        if k in (curses.KEY_RIGHT, 9, ord("l")): focus = 1
        elif k in (curses.KEY_LEFT, ord("h")): focus = 0
        elif k in (curses.KEY_UP, ord("k")):
            if focus == 0: bi, si = max(0, bi - 1), 0
            else: si = max(0, si - 1)
        elif k in (curses.KEY_DOWN, ord("j")):
            if focus == 0: bi, si = min(len(names) - 1, bi + 1), 0
            else: si = min(max(0, len(sess) - 1), si + 1)
        elif k in (10, 13, curses.KEY_ENTER):
            if focus == 0: focus = 1
            else:
                open(result, "w").write(newres(cur_b) if sess[si]["mtime"] is None else sess[si]["id"]); return 0

def main():
    if len(sys.argv) < 2: return 2
    cur = current_branch()
    if not cur: return 2
    pdir = os.path.expanduser("~/.claude/projects/" + re.sub(r"[^A-Za-z0-9]", "-", os.getcwd()))
    if not os.path.isdir(pdir): return 2
    groups = scan(pdir)
    if not groups: return 2
    return curses.wrapper(ui, groups, cur, sys.argv[1])

sys.exit(main())
