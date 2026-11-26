#!/usr/bin/env bash
# Optional: create a desktop launcher for Black Arena.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DESKTOP_DIR="${HOME}/.local/share/applications"
mkdir -p "$DESKTOP_DIR"
cat > "$DESKTOP_DIR/black-arena.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Black Arena
Comment=AI-versus-AI adversarial research playground (Meridian engine)
Exec=${HERE}/start.sh
Icon=applications-system
Terminal=true
Categories=Development;Science;
DESKTOP
chmod +x "$HERE/start.sh"
echo "launcher written to $DESKTOP_DIR/black-arena.desktop"
echo "(optional: copy to ~/Desktop for a desktop icon)"
