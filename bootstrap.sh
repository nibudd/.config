#!/usr/bin/env bash
set -euo pipefail

# The repo lives at ~/.config on macOS and at ~/dotconfig on Linux, where
# ~/.config already holds system files. Use wherever this script sits.
CONFIG_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
XDG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}"
ZSH_CUSTOM="${ZSH_CUSTOM:-$HOME/.oh-my-zsh/custom}"

link() {
  local src="$1" dst="$2"
  if [ -L "$dst" ]; then
    echo "  skip (already linked): $dst"
  elif [ -e "$dst" ]; then
    echo "  WARN: $dst exists and is not a symlink — skipping"
  else
    mkdir -p "$(dirname "$dst")"
    ln -s "$src" "$dst"
    echo "  linked: $dst -> $src"
  fi
}

echo "Creating symlinks..."
# nvim and git read from ~/.config. When the repo is ~/.config they are
# already in place; otherwise link them in.
if [ "$CONFIG_DIR" != "$XDG_DIR" ]; then
  link "$CONFIG_DIR/nvim"       "$XDG_DIR/nvim"
  link "$CONFIG_DIR/git/ignore" "$XDG_DIR/git/ignore"
fi
link "$CONFIG_DIR/.tmux.conf"       "$HOME/.tmux.conf"
link "$CONFIG_DIR/omz/aliases.zsh"  "$ZSH_CUSTOM/aliases.zsh"
link "$CONFIG_DIR/zsh/zshrc"        "$HOME/.zshrc"
link "$CONFIG_DIR/zsh/p10k.zsh"     "$HOME/.p10k.zsh"
mkdir -p "$HOME/.claude"
link "$CONFIG_DIR/claude/settings.json"   "$HOME/.claude/settings.json"
link "$CONFIG_DIR/claude/CLAUDE.md"       "$HOME/.claude/CLAUDE.md"
link "$CONFIG_DIR/claude/keybindings.json" "$HOME/.claude/keybindings.json"
link "$CONFIG_DIR/claude/skills"          "$HOME/.claude/skills"
link "$CONFIG_DIR/claude/agents"          "$HOME/.claude/agents"
link "$CONFIG_DIR/claude/output-styles"   "$HOME/.claude/output-styles"
link "$CONFIG_DIR/claude/hooks"           "$HOME/.claude/hooks"
link "$CONFIG_DIR/claude/statusline.sh"   "$HOME/.claude/statusline.sh"
[ -e "$HOME/.claude/machine.md" ] || : > "$HOME/.claude/machine.md"

echo "Setting up Claude working docs..."
if [ -d "$HOME/.claude-work/.git" ]; then
  echo "  skip (already cloned): $HOME/.claude-work"
elif git clone -q git@github.com:nibudd/.claude-work.git "$HOME/.claude-work" 2>/dev/null; then
  echo "  cloned: $HOME/.claude-work"
else
  mkdir -p "$HOME/.claude-work"
  echo "  WARN: clone failed (ssh auth not set up yet?) — created empty $HOME/.claude-work"
  echo "        re-run once 'gh auth login' succeeds to recover previous worklogs"
fi
