# --- branch-aware `claude -r` picker ---
# Install as ~/.config/fish/functions/claude.fish (fish autoloads it).
function claude
    set -l pick $HOME/.claude/bin/claude-branch-picker.py
    set -l marker $HOME/.claude/.switch-requested
    if test (count $argv) -eq 1; and contains -- $argv[1] -r --resume
        while true
            set -l res (mktemp)
            python3 $pick $res
            set -l rc $status
            if test $rc -eq 2
                rm -f $res
                command claude $argv
                return
            end
            if test $rc -ne 0
                rm -f $res
                return
            end
            set -l id (cat $res)
            rm -f $res $marker
            if string match -q 'NEW*' -- $id
                # result is NEW:<branch> or NEWREPORT:<branch>:<id1,id2,...>
                set -l br ""
                set -l rid ""
                set -l rep ""
                if string match -q 'NEWREPORT:*' -- $id
                    set -l rest (string replace 'NEWREPORT:' '' -- $id)
                    set br (string replace -r ':[^:]*$' '' -- $rest)
                    set rid (string replace -r '^.*:' '' -- $rest)
                else
                    set br (string replace 'NEW:' '' -- $id)
                end
                if test "$br" != HEAD; and test "$br" != (git rev-parse --abbrev-ref HEAD)
                    if not git checkout $br
                        echo "Could not switch to $br; staying put." >&2
                        continue
                    end
                end
                if test -n "$rid"
                    for one in (string split , -- $rid)
                        echo "Generating report of session $one..." >&2
                        set -l f (python3 $HOME/.claude/bin/claude-session-report.py $one)
                        if test $status -eq 0; and test -f "$f"
                            set rep (string join \n -- "$rep" "## Session $one (full report: $f)" "" (string collect < $f) "" | string collect)
                        end
                    end
                end
                if test -n "$rep"
                    set -l prompt "Context from previous sessions:
$rep
Acknowledge briefly and wait for my next instruction."
                    command claude $prompt
                else
                    if test -n "$rid"
                        echo "Report unavailable; starting a plain new session." >&2
                    end
                    command claude
                end
            else
                command claude --resume $id
            end
            test -f $marker; or break
        end
    else
        command claude $argv
    end
end
