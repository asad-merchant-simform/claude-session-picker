# Branch-aware `claude -r` picker

Replaces the default `claude -r` session list with a two-pane picker: git
branches on the left, the sessions recorded on that branch on the right. It can
also start a new session on a branch, seeded with AI-written reports of earlier
sessions.

## Components

| Piece | Location | Role |
|---|---|---|
| `claude()` shell function | `~/.bashrc` (section "branch-aware `claude -r` picker") | Wraps the `claude` command and orchestrates the flow |
| `claude-branch-picker.py` | `~/.claude/bin/` | Curses UI; writes the user's choice to a result file |
| `claude-session-report.py` | `~/.claude/bin/` | Builds ONE handoff document for the marked sessions: local facts + staleness check + short AI narratives |
| `claude_sessions.py` | `~/.claude/bin/` | Shared module: transcript parsing, search index, branch grouping, staleness check, handoff builder |
| `/switch` slash command | `~/.claude/commands/switch.md` | Lets you return to the picker from inside a session |

## Usage

Only the exact forms `claude -r` and `claude --resume` (no other arguments) are
intercepted. Every other invocation passes straight to the real binary via
`command claude "$@"`.

### Picker keys

| Key | Action |
|---|---|
| `↑`/`↓`, `j`/`k` | Move in the focused pane (moving in Branches resets the session cursor) |
| `→`, `Tab`, `l` | Focus sessions pane |
| `←`, `h` | Focus branches pane |
| `Enter` | Branches pane: focus sessions. Sessions pane: resume the session, or start new if on the "+ New session" row |
| `n` | Start a new session on the highlighted branch |
| `r` | (Sessions pane) mark or unmark a session as a handoff source (shown with `★`; `★⚠` when it is stale for the highlighted branch) |
| `/` or click the search bar | Search the sessions of the **selected branch** by name. While the bar is active every key is text. `Enter`/`↓` jumps to the results, `Esc` clears the query and leaves the bar |
| `q` / `Esc` | Quit |
| Mouse drag on the divider | Resize the branches/sessions panes freely (divider highlights on hover and while dragging) |
| `[` / `]` | Narrow / widen the branches pane by 2 columns (keyboard fallback) |

The current branch is listed first and marked `*`. Each branch shows its session
count. Sessions show age (`3h ago`) and a title.

### Starting a new session with context

1. Focus a session and press `r` to mark one or more sessions (`★`).
2. Press `n`, or `Enter` on the "+ New session" row.
3. The shell function generates a report for each marked session and starts
   `claude` with a first prompt containing those reports. Claude acknowledges
   and waits for your instruction.

If a different branch was selected, the function runs `git checkout <branch>`
first. If checkout fails, you stay on the current branch and return to the picker.

### Switching from inside a session

Run `/switch`, then `/exit`. The slash command creates the marker file
`~/.claude/.switch-requested`; when the session exits, the shell function sees
the marker and reopens the picker. Without the marker, the loop ends after the
session.

## How it works

### `claude()` (bashrc)

1. Intercept `-r`/`--resume`. Otherwise delegate to the real `claude`.
2. Loop: run the picker with a temp result file and read the exit code.
   - `2`: nothing to show (not a git repo, no project dir, or no sessions with
     a branch). Falls back to plain `claude -r`.
   - other non-zero (`1`): cancelled. Return.
   - `0`: read the result string:
     - `<session-id>`: `claude --resume <id>`
     - `NEW:<branch>`: checkout if needed, start a fresh session
     - `NEWREPORT:<branch>:<id1,id2,...>`: checkout if needed, generate reports,
       start a session seeded with them
3. Repeat while `~/.claude/.switch-requested` exists.

### `claude-branch-picker.py <result-file>`

- Locates the project's transcript directory:
  `~/.claude/projects/<cwd with every non-alphanumeric char replaced by "-">`.
- Scans each `*.jsonl` transcript with regexes:
  - Branch: the **last** `"gitBranch"` value in the file. Files with none are skipped.
  - Title: the last `"aiTitle"`, otherwise the first plain-string user message
    with tags stripped, otherwise `(untitled)`.
- Groups sessions by branch, sorted newest first by file mtime.
- Exit codes: `0` chosen, `1` cancelled, `2` nothing to show.

### `claude_sessions.py` (shared, no model calls)

- **Parsing:** for each transcript it extracts every branch seen (a session is listed under *all* of
  them; a detached `HEAD` only counts when it is the sole branch), title, first/last user prompt, last
  activity time, and the files the session **edited or wrote** (Edit, Write, NotebookEdit, MultiEdit
  calls; reads and shell-made changes are not tracked).
- **Index:** results are cached in `~/.claude/cache/session-index.json`, refreshed when a transcript's
  mtime or size changes. It is safe to delete. If a transcript can't be parsed it falls back to a
  title-only record; an unreadable cache is rebuilt.
- **Search:** case-insensitive; every word must appear in title, first/last prompt or touched file
  paths (full path or filename).
- **Staleness** (`staleness(session, target_branch)`): finds the target branch's last commit made
  before the session's last activity (`git rev-list -1 --before=...`), then flags the session when
  (a) a file it edited changed since, by commits (`git diff --name-only`) or, on the checked-out branch,
  by uncommitted changes, or (b) the session did not run on the target branch. A session that edited no
  files is never stale. Rebased history shows up as "commits since" (safe direction). File-level only,
  not line-level. Problems (not a repo, branch missing) produce a note, never an error.

### `claude-session-report.py [--target BRANCH] ID[,ID...]`

- Prints the path of one handoff file (`~/.claude/reports/handoff-<hash>.md`), rebuilt on every run so
  the staleness check is current. `BRANCH` defaults to the checked-out branch.
- Structure: Sources, Staleness check, Files touched (union; files shared by several sessions are
  flagged), then a narrative per session.
- Facts are extracted locally. Only the narrative (Goal, Key decisions, Open items, under 250 words) is
  written by `claude -p --model sonnet`, cached per session in `~/.claude/reports/<id>.narrative.md`
  until the transcript changes. If the model call fails, a raw excerpt is used and nothing is cached.
- Total size is capped at about 800 words; if exceeded, the oldest narrative is shortened first (never
  below 40 words).
- `~/.claude/projects/<project>/*.jsonl` is only read, never modified.

## Picker display

- A session that ran on several branches is listed under each, with a dim `also on: <branch>` note.
- A detail strip above the key hint describes the highlighted session, e.g.
  `3 files · 2 commits since · ⚠ stale: picker.py, report.py · also on develop`, or
  `✓ touched files unchanged`, or `no files edited, nothing to go stale`. It is relative to the branch
  whose sessions you are viewing. Staleness never blocks anything.

## Limitations

- Must be run from the project's working directory; the project dir is derived
  from `$PWD`.
- Sessions with no `gitBranch` entry are not listed.
- Staleness is date-based (transcripts store no commit hash): clock skew or rewritten commit dates can cause false warnings. Edits made via shell commands are not seen.
- Whole transcripts are read into memory on every picker launch, which may be
  slow with many or large sessions.
- Report generation uses the `sonnet` model and costs tokens; the first report
  per session adds latency.
- `git checkout` can fail on uncommitted changes; the picker reopens.
- Search is per branch: each branch keeps its own query for the life of the picker, and it only ever filters that branch's sessions. Matching is case-insensitive on the session title; every word typed must appear. The "+ New session" row is never filtered, and report marks (★) are kept while filtering.
- Both panes scroll to keep the highlighted row visible. The header shows `↑N`/`↓N` for rows hidden above/below, and the sessions header shows `position/matches`.
- Requires `python3` and a terminal that supports `curses`.
- The mouse pointer changes to a horizontal-resize arrow over the divider (OSC 22 escape sequence). This only works in terminals that support it, e.g. kitty, foot, WezTerm, Ghostty, recent xterm. Others (GNOME Terminal/VTE, Windows Terminal, tmux by default) ignore it; the divider still highlights on hover there.
- Mouse events are decoded by the script itself (SGR mode), not by curses, because ncurses drops hover events. Keypad mode is off for the same reason; arrow keys are decoded manually.
- Mouse resizing needs a terminal that reports mouse events (xterm-compatible; most modern terminals). The width resets each time the picker opens. The pane is kept between 10 columns and the terminal width minus 15.

## Files

- `~/.claude/projects/<project>/*.jsonl`: session transcripts (read only)
- `~/.claude/reports/<session-id>.md`: cached reports
- `~/.claude/.switch-requested`: transient marker for `/switch`

## Associated files

| Path | Purpose | Required |
|---|---|---|
| `~/.bashrc` (lines starting at `# --- branch-aware claude -r picker ---`) | `claude()` wrapper function | Yes |
| `~/.claude/bin/claude-branch-picker.py` | Curses picker | Yes |
| `~/.claude/bin/claude-session-report.py` | Session report generator | Yes (only for reports) |
| `~/.claude/commands/switch.md` | `/switch` slash command | Optional |
| `~/.claude/bin/README.md` | This document | No |
| `~/.claude/bin/__pycache__/` | Python bytecode cache | Auto-generated |
| `~/.claude/reports/` | Cached reports | Auto-created |
| `~/.claude/.switch-requested` | Transient marker | Auto-created/removed |
| `~/.claude/projects/<project>/*.jsonl` | Claude Code's own transcripts | Provided by Claude Code |

## Setup (new machine)

Prerequisites: bash, `python3` (3.7+, standard library only), `git`, a terminal
with `curses`, and the `claude` CLI on `PATH`.

1. Copy the two scripts into place and make them executable:
   ```bash
   mkdir -p ~/.claude/bin ~/.claude/commands
   cp claude-branch-picker.py claude-session-report.py ~/.claude/bin/
   chmod +x ~/.claude/bin/*.py
   ```
2. Add the `claude()` function to `~/.bashrc`. On this machine, copy it from
   the existing file (adjust line numbers if `.bashrc` has changed):
   ```bash
   grep -n "branch-aware" ~/.bashrc      # find the start
   sed -n '147,190p' ~/.bashrc           # print the function block
   ```
   Paste that block into `~/.bashrc` on the new machine.
3. (Optional) Create `~/.claude/commands/switch.md`:
   ```markdown
   ---
   description: Switch to another branch/session via the branch picker
   allowed-tools: Bash(touch:*)
   ---
   !`touch ~/.claude/.switch-requested`

   Switch requested. Tell the user to type `/exit` now; the branch/session picker will reopen automatically. Say nothing else.
   ```
4. Reload the shell: `source ~/.bashrc`.
5. Verify from inside a git repo that already has Claude sessions:
   ```bash
   type claude        # should say "claude is a function"
   claude -r          # should open the two-pane picker
   ```

Troubleshooting:
- Picker never appears and plain `claude -r` opens: not in a git repo, no
  sessions for this directory, or no session has a recorded branch.
- `type claude` doesn't show a function: `.bashrc` wasn't reloaded, or it is not
  sourced by your shell (login shells may need it sourced from `~/.bash_profile`).
- Reports fall back to a raw digest: `claude -p` failed or timed out; check that
  `claude -p "hi"` works from the shell.
