#!/bin/sh
# Use GNOME's own keyboard on the exhibit and the lock screen.
set -eu
state=${XDG_STATE_HOME:-"$HOME/.local/state"}/malecns-x2/floating-keyboard
entry=${XDG_CONFIG_HOME:-"$HOME/.config"}/autostart/malecns-x2-keyboard.desktop

# Retire only the floating keyboard installed by an earlier exhibit version.
if [ -f "$state/saved" ]; then
  if [ -f "$entry" ] && grep -Fxq 'Name=Exhibit floating keyboard' "$entry"; then
    if [ -f "$state/previous.desktop" ]; then cp -p "$state/previous.desktop" "$entry"; else rm "$entry"; fi
    # Use the session bus owner's PID, not a blanket kill of every keyboard.
    owner=$(busctl --user call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus GetConnectionUnixProcessID s org.onboard.Onboard 2>/dev/null || :)
    case "$owner" in 'u '*)
      pid=${owner#u }
      if [ "$(ps -o comm= -p "$pid")" = onboard ] && [ "$(stat -c %u "/proc/$pid")" = "$(id -u)" ]; then
        kill -TERM "$pid" 2>/dev/null || :
      fi ;;
    esac
  fi
  if [ -f "$state/blocker-enabled-here" ]; then
    if gnome-extensions list --enabled | grep -Fxq 'block-caribou-36@lxylxy123456.ercli.dev' || \
       gsettings get org.gnome.shell enabled-extensions | grep -Fq 'block-caribou-36@lxylxy123456.ercli.dev'; then
      gnome-extensions disable block-caribou-36@lxylxy123456.ercli.dev
    fi
  fi
  while IFS="$(printf '\t')" read -r key value; do
    case "$key" in /org/onboard/*|/org/gnome/desktop/interface/toolkit-accessibility)
      if [ -n "$value" ]; then dconf write "$key" "$value"; else dconf reset "$key"; fi ;;
    esac
  done < "$state/saved"
  rm -f "$state/saved" "$state/previous.desktop" "$state/blocker-enabled-here"
fi

# Chrome and other desktop applications must inherit the same system IM at login.
# im-config owns .xinputrc; do not replace it ourselves.
if command -v im-config >/dev/null && ! grep -qx 'run_im ibus' "$HOME/.xinputrc" 2>/dev/null; then
  im-config -n ibus
fi
if command -v gsettings >/dev/null && gsettings list-schemas | grep -Fxq org.gnome.desktop.a11y.applications; then
  gsettings set org.gnome.desktop.a11y.applications screen-keyboard-enabled true
fi
