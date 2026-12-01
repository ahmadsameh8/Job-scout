#!/bin/sh
cd "$(dirname "$0")" || exit 1

for py in python3 python; do
  if command -v "$py" >/dev/null 2>&1 && "$py" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
    echo "Starting Job Scout. Keep this terminal open while you use it; press Ctrl+C to quit."
    exec "$py" scout.py app
  fi
done

echo "Job Scout needs Python 3.10 or newer, and it was not found." >&2
echo "  Debian/Ubuntu: sudo apt install python3" >&2
echo "  Fedora:        sudo dnf install python3" >&2
echo "  Arch:          sudo pacman -S python" >&2
exit 1
