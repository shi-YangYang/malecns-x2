// GNOME 42: suppress Shell gestures only while the exhibit owns its session name.
// Do not grab the touchscreen: the web app still needs pinch, scroll and two-key input.
const {Gio} = imports.gi;
const Main = imports.ui.main;
let watch;
const previous = new Map();

function block() {
    for (const action of [Main.overview._swipeTracker,
        Main.wm._workspaceAnimation?._swipeTracker, global.stage.get_action('app-switch')]) {
        if (action && !previous.has(action)) {
            previous.set(action, action.enabled);
            action.enabled = false;
        }
    }
}

function restore() {
    for (const [action, enabled] of previous)
        action.enabled = enabled;
    previous.clear();
}

function enable() {
    watch = Gio.bus_watch_name(Gio.BusType.SESSION, 'org.malecns.Kiosk',
        Gio.BusNameWatcherFlags.NONE, block, restore);
}

function disable() {
    Gio.bus_unwatch_name(watch);
    restore();
}
