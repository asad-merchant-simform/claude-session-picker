# --- branch-aware `claude -r` picker ---
claude() {
  # All locals are declared once, up front: re-running `local x` inside a loop prints x in zsh.
  local pick="$HOME/.claude/bin/claude-branch-picker.py" marker="$HOME/.claude/.switch-requested"
  local res rc id br rid rep prompt one f
  if [ "$#" -eq 1 ] && { [ "$1" = "-r" ] || [ "$1" = "--resume" ]; }; then
    while :; do
      res=$(mktemp); python3 "$pick" "$res"; rc=$?
      if [ $rc -eq 2 ]; then rm -f "$res"; command claude "$@"; return; fi
      if [ $rc -ne 0 ]; then rm -f "$res"; return; fi
      id=$(cat "$res"); rm -f "$res" "$marker"
      if [ "${id#NEW}" != "$id" ]; then
        rid=""; rep=""; prompt=""
        br="${id#NEW:}"
        if [ "${id#NEWREPORT:}" != "$id" ]; then br="${id#NEWREPORT:}"; rid="${br##*:}"; br="${br%:*}"; fi
        if [ "$br" != "HEAD" ] && [ "$br" != "$(git rev-parse --abbrev-ref HEAD)" ]; then
          git checkout "$br" || { echo "Could not switch to $br; staying put." >&2; continue; }
        fi
        if [ -n "$rid" ]; then
          # zsh does not word-split unquoted expansions; (s:,:) splits on commas
          for one in ${(s:,:)rid}; do
            echo "Generating report of session $one..." >&2
            f=$(python3 "$HOME/.claude/bin/claude-session-report.py" "$one") && [ -f "$f" ] && {
              rep="$rep
## Session $one (full report: $f)

$(cat "$f")
"; }
          done
        fi
        if [ -n "$rep" ]; then
          prompt="Context from previous sessions:
$rep
Acknowledge briefly and wait for my next instruction."
          command claude "$prompt"
        else
          [ -n "$rid" ] && echo "Report unavailable; starting a plain new session." >&2
          command claude
        fi
      else command claude --resume "$id"; fi
      [ -f "$marker" ] || break
    done
  else
    command claude "$@"
  fi
}
