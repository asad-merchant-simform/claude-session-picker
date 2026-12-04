#!/usr/bin/env bash
# Installs the branch-aware `claude -r` picker for bash, zsh or fish. Safe to re-run.
#
# Usage: ./install.sh [--shell bash|zsh|fish|all]
#   default: the shell named by $SHELL (your login shell)
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MARK='branch-aware `claude -r` picker'

target=""
while [ $# -gt 0 ]; do
  case "$1" in
    --shell) target="${2:-}"; shift 2 ;;
    --shell=*) target="${1#--shell=}"; shift ;;
    -h|--help) sed -n '2,6p' "$0"; exit 0 ;;
    *) echo "Unknown argument: $1 (try --help)" >&2; exit 1 ;;
  esac
done
[ -n "$target" ] || target="$(basename "${SHELL:-}")"

command -v python3 >/dev/null || { echo "python3 is required" >&2; exit 1; }
command -v git >/dev/null || { echo "git is required" >&2; exit 1; }
command -v claude >/dev/null || echo "warning: claude CLI not found on PATH" >&2

# --- shell-independent files -------------------------------------------------
mkdir -p "$HOME/.claude/bin" "$HOME/.claude/commands"
cp "$here/files/bin/"*.py "$HOME/.claude/bin/"
chmod +x "$HOME/.claude/bin/"*.py
cp "$here/files/commands/switch.md" "$HOME/.claude/commands/switch.md"
cp "$here/files/README-technical.md" "$HOME/.claude/bin/README.md"

# --- per-shell function ------------------------------------------------------
# append_snippet <rc file> <snippet file> : append once, with a backup of the rc file
append_snippet() {
  local rc="$1" snippet="$2"
  if grep -qF "$MARK" "$rc" 2>/dev/null; then
    echo "$rc already contains the claude() function; leaving it unchanged."
  else
    [ -f "$rc" ] && cp "$rc" "$rc.bak.$(date +%s)"
    { echo; cat "$snippet"; } >> "$rc"
    echo "Added claude() function to $rc (backup saved alongside)."
  fi
}

install_bash() {
  append_snippet "$HOME/.bashrc" "$here/files/bashrc-snippet.sh"
  reload="source ~/.bashrc"
}
install_zsh() {
  append_snippet "${ZDOTDIR:-$HOME}/.zshrc" "$here/files/zshrc-snippet.zsh"
  reload="source ${ZDOTDIR:-~}/.zshrc"
}
install_fish() {
  local dir="${XDG_CONFIG_HOME:-$HOME/.config}/fish/functions" dest
  dest="$dir/claude.fish"
  mkdir -p "$dir"
  if [ -f "$dest" ] && cmp -s "$dest" "$here/files/claude.fish"; then
    echo "$dest is already up to date."
  else
    [ -f "$dest" ] && cp "$dest" "$dest.bak.$(date +%s)" && echo "Existing $dest backed up."
    cp "$here/files/claude.fish" "$dest"
    echo "Installed fish function to $dest."
  fi
  reload="open a new fish session (functions are autoloaded)"
}

reload=""
case "$target" in
  bash) install_bash ;;
  zsh)  install_zsh ;;
  fish) install_fish ;;
  all)
    found=0
    for sh in bash zsh fish; do
      if command -v "$sh" >/dev/null 2>&1; then "install_$sh"; found=1; else echo "Skipping $sh (not installed)."; fi
    done
    [ "$found" = 1 ] || { echo "No supported shell found." >&2; exit 1; }
    reload="reload or reopen your shell" ;;
  *)
    echo "Unsupported shell '$target'. Supported: bash, zsh, fish. Use --shell to choose one." >&2
    exit 1 ;;
esac
echo "Done. Next: $reload — then, in a git repo with sessions, run: claude -r"
