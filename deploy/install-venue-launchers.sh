#!/bin/sh
# Install two distinct Chrome app shortcuts as the signed-in Ubuntu exhibition user.
set -eu
menu=${XDG_DATA_HOME:-"$HOME/.local/share"}/applications
desktop=${X2_DESKTOP_DIR:-$(xdg-user-dir DESKTOP 2>/dev/null || printf '%s/Desktop' "$HOME")}
[ -n "$desktop" ] && [ "$desktop" != "$HOME" ] || { echo 'No desktop folder is configured' >&2; exit 1; }
mkdir -p "$desktop" "$menu"
work=$(mktemp -d); temp=$work/malecns.desktop; trap 'rm -f "$temp"; rmdir "$work"' EXIT
install_app() {
  id=$1;name=$2;path=$3
  cat > "$temp" <<EOF
[Desktop Entry]
Version=1.0
Type=Application
Name=$name
Exec=/usr/bin/google-chrome --new-window --app=http://127.0.0.1:8765/$path
Icon=applications-science
Terminal=false
Categories=Education;
EOF
  if command -v desktop-file-validate >/dev/null 2>&1; then desktop-file-validate "$temp"; fi
  for dir in "$menu" "$desktop"; do
    dest=$dir/malecns-x2-$id.desktop
    if ! cmp -s "$temp" "$dest"; then install -m 755 "$temp" "$dest"; fi
    if [ "$dir" = "$desktop" ] && command -v gio >/dev/null 2>&1; then
      gio set "$dest" metadata::trusted true 2>/dev/null || :
    fi
    printf '%s -> /%s\n' "$dest" "$path"
  done
}
install_app display '果蝇大屏（只读映射）' wall
install_app control 'X2 玩家控制屏' control
