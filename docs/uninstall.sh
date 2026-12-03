#!/bin/sh
# thaum uninstaller - curl -fsSL https://acnologiaslayer.github.io/thaum/uninstall.sh | sh
set -eu
THAUM_HOME="${THAUM_HOME:-$HOME/.thaum}"
VENV_DIR="$THAUM_HOME/venv"
LINK="$HOME/.local/bin/thaum"
removed=0

# 1. pipx-managed install
if command -v pipx >/dev/null 2>&1 && pipx list 2>/dev/null | grep -q thaum; then
  echo "==> removing via pipx"
  pipx uninstall thaum && removed=1
fi

# 2. isolated venv (the installer's default) + symlink
if [ -d "$VENV_DIR" ]; then
  echo "==> removing venv at $VENV_DIR"
  rm -rf "$VENV_DIR" && removed=1
fi
if [ -L "$LINK" ] || [ -f "$LINK" ]; then
  echo "==> removing $LINK"
  rm -f "$LINK" && removed=1
fi

# 3. pip --user install
if [ "$removed" -eq 0 ]; then
  for cand in python3 python; do
    if command -v "$cand" >/dev/null 2>&1; then
      "$cand" -m pip uninstall -y thaum 2>/dev/null && removed=1 && break
    fi
  done
fi

if [ "$removed" -eq 1 ]; then
  echo "thaum removed. Config remains at $THAUM_HOME (delete manually if desired)."
else
  echo "thaum did not appear to be installed."
fi
