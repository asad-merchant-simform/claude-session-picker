# Handoff: branch-aware `claude -r` session picker

## What it is
A shell wrapper plus two Python scripts that replace `claude -r` with a two-pane
picker (git branches | sessions on that branch). You can resume a session, start
a new one on a branch (auto `git checkout`), or start a new one seeded with
AI-generated reports of earlier sessions. `/switch` inside Claude returns to the
picker after `/exit`.

## Contents of this package
```
claude-branch-picker-handoff/
├── HANDOFF.md                  this file
├── install.sh                  idempotent installer
├── tests/test_claude_sessions.py  unit tests (python3 -m unittest discover -s tests)
└── files/
    ├── bashrc-snippet.sh       bash: claude() function, appended to ~/.bashrc
    ├── zshrc-snippet.zsh       zsh: claude() function, appended to ~/.zshrc
    ├── claude.fish             fish: function file, installed to ~/.config/fish/functions/
    ├── bin/
    │   ├── claude-branch-picker.py    curses UI
    │   ├── claude-session-report.py   builds the combined handoff document
    │   └── claude_sessions.py         shared module: parsing, index, search, staleness, handoff builder
    ├── commands/switch.md      /switch slash command
    └── README-technical.md     internals, key bindings, limitations
```

Install destinations:

| Package file | Installed to |
|---|---|
| `files/bin/*.py` (3 files) | `~/.claude/bin/` |
| `files/commands/switch.md` | `~/.claude/commands/switch.md` |
| `files/bashrc-snippet.sh` | appended to `~/.bashrc` (bash) |
| `files/zshrc-snippet.zsh` | appended to `${ZDOTDIR:-~}/.zshrc` (zsh) |
| `files/claude.fish` | `${XDG_CONFIG_HOME:-~/.config}/fish/functions/claude.fish` (fish) |
| `files/README-technical.md` | `~/.claude/bin/README.md` |

## Requirements
- Linux/macOS with bash, zsh or fish (the installer script itself needs bash)
- `python3` (3.7+, standard library only; needs `curses`)
- `git`
- `claude` CLI on `PATH`

## Setup
Automatic (detects your login shell from `$SHELL`):
```bash
cd claude-branch-picker-handoff
./install.sh                 # bash, zsh or fish, whichever $SHELL is
./install.sh --shell zsh     # force a shell: bash | zsh | fish | all
```
What it does per shell (always safe to re-run):

| Shell | Action |
|---|---|
| bash | appends the function to `~/.bashrc` unless already present (timestamped backup first) |
| zsh | appends the zsh version to `${ZDOTDIR:-~}/.zshrc` unless already present (backup first) |
| fish | copies `claude.fish` to `~/.config/fish/functions/claude.fish` (autoloaded; an existing different file is backed up first) |
| all | every one of the above whose shell is installed |

The scripts, `/switch` command and technical README are installed the same way for every shell.
Then reload: `source ~/.bashrc`, `source ~/.zshrc`, or just open a new fish session.

Manual (bash shown; swap the snippet/destination for zsh or fish):
```bash
mkdir -p ~/.claude/bin ~/.claude/commands
cp files/bin/*.py ~/.claude/bin/ && chmod +x ~/.claude/bin/*.py
cp files/commands/switch.md ~/.claude/commands/
cat files/bashrc-snippet.sh >> ~/.bashrc          # zsh: files/zshrc-snippet.zsh >> ~/.zshrc
source ~/.bashrc                                  # fish: cp files/claude.fish ~/.config/fish/functions/
```

## Verify
In a git repo where you have used Claude before:
```bash
type claude     # -> "claude is a function" (fish: "claude is a function with definition")
claude -r       # -> two-pane picker
```

## Usage summary
- `claude -r` / `claude --resume` (exactly these, no extra args) opens the picker.
  Everything else runs the normal `claude`.

| Key / action | Effect |
|---|---|
| `↑ ↓` or `j k` | Move in the focused pane; the list scrolls to keep the cursor visible |
| `→` / `Tab` / `l`, `←` / `h` | Focus sessions / branches pane |
| `Enter` | Resume the session, or start a new one on the "+ New session" row |
| `n` | New session on the highlighted branch |
| `r` | Mark a session as a handoff source (★); marks persist across branches |
| `/` or click the search bar | Search the **selected branch's** sessions by name (live, case-insensitive, all words must match). Each branch keeps its own query. `Enter`/`↓` go to results, `Esc` clears and leaves the bar |
| Drag the divider, or `[` `]` | Resize the panes. The pointer becomes a resize arrow in terminals supporting OSC 22 (kitty, foot, WezTerm, Ghostty, recent xterm); elsewhere the divider just highlights |
| `q` / `Esc` | Quit (`Esc` first leaves the search bar if it is active) |
| `/switch` then `/exit` (inside Claude) | Reopens the picker |

Cross-branch handoff: mark a session with `r`, move to another branch, press `n`.
The target branch is checked out and the new session starts with ONE combined handoff:
locally extracted facts, a **staleness check**, the union of files touched, and a short narrative
per session (capped at about 800 words). A session can be listed under every branch it ran on
(`also on: ...`). Stale sessions can still be used: the warning never blocks, it tells Claude to
re-read the changed files first.

### How staleness is found (no AI)
1. Last activity time of the session, from its transcript.
2. Files it edited/wrote (Edit/Write/NotebookEdit calls; reads and shell edits are not tracked).
3. The target branch's last commit before that time (`git rev-list -1 --before=...`).
4. Touched files changed since then: committed (`git diff --name-only`) or, on the checked-out
   branch, uncommitted. Also stale if the session ran on a different branch than the target.
5. Shown as `⚠` on marked sessions, in a one-line detail strip for the highlighted session, and
   as a section at the top of the handoff prompt.

Full details: `files/README-technical.md`.

## Changelog
- v1: branch/session picker, new session with report handoff, `/switch`.
- v2: draggable divider (mouse + `[` `]`), hover highlight and pointer change.
- v3: per-branch search bar (`/`), scrolling fix for long branch/session lists.
- v4: installer detects bash/zsh/fish (`--shell` override); zsh and fish versions of the function.
- v5: sessions listed under every branch they ran on; search also covers prompts and touched files
  (cached index); staleness check; combined, size-capped handoff built from local facts; new shared
  module `claude_sessions.py`; unit tests. The shell functions now call the report script once with
  `--target <branch>`.

## Known limitations
- The zsh and fish versions are ports of the bash function (fish uses different syntax; zsh avoids
  `local` re-declarations in loops). They were written carefully but **not run** on a real zsh/fish when this
  package was prepared; test them first on those shells.
- Run from the project's working directory (transcript folder is derived from `$PWD`).
- Sessions without a recorded branch are not shown.
- The first launch after many new/changed sessions is slower (the index cache is then reused).
- Staleness is date-based (no commit hash is stored in transcripts) and file-level; clock skew or
  rewritten commit dates can cause false warnings, and shell-made edits are not seen.
- Reports call `claude -p --model sonnet` (costs tokens, adds latency on first use).
- `git checkout` can fail with uncommitted changes; the picker then reopens.
- The scripts depend on Claude Code's transcript format (`gitBranch`, `aiTitle`
  fields in `~/.claude/projects/*.jsonl`), which is not a stable public API and
  may change between versions.

## Uninstall
Remove the `# --- branch-aware ... ---` block (the `claude()` function) from
`~/.bashrc` / `~/.zshrc` (or delete `~/.config/fish/functions/claude.fish`), then delete `~/.claude/bin/claude-branch-picker.py`, `~/.claude/bin/claude_sessions.py`, `~/.claude/cache/session-index.json`,
`~/.claude/bin/claude-session-report.py`, `~/.claude/commands/switch.md` and
optionally `~/.claude/reports/`.
