"""Serve only the declared UI resources, from a checkout or an installed wheel."""
from importlib.resources import files
import json
from pathlib import Path
import re

from malecns_lab.exhibit.media import FACES


def _frontend_root():
    package = Path(__file__).resolve().parent
    # Source launcher and the offline Docker image use the same repository layout.
    if package.parent.name == "src" and package.parent.parent.name == "backend":
        checkout = package.parents[2] / "frontend"
        if (checkout / "manifest.json").is_file():
            return checkout
    return files("malecns_frontend_assets")


class FrontendAssets:
    def __init__(self):
        root = self.root = _frontend_root()
        atlas = files("malecns_lab.exhibit") / "atlas_data"
        self.fixed = {
            "control.html": (root / "pages" / "control.html", "text/html"),
            "display.html": (root / "pages" / "display.html", "text/html"),
            "exhibit.css": (root / "src" / "styles" / "exhibit.css", "text/css"),
            "message.css": (root / "src" / "styles" / "message.css", "text/css"),
            "pico.css": (root / "public" / "vendor" / "pico.css", "text/css"),
            "atlas.json": (atlas / "atlas.json", "application/json"),
            "morphologies.json": (atlas / "morphologies.json", "application/json"),
        }
        for key in FACES:
            for ext, mime in (("mp4", "video/mp4"), ("png", "image/png")):
                name = f"faces/{key}.{ext}"
                self.fixed[name] = (root / "public" / name, mime)
        self._registry = self._registry_from((root / "manifest.json").read_bytes())

    def _registry_from(self, raw):
        manifest = json.loads(raw)
        entries = {**self.fixed, **{module: (self.root / "src" / module, "text/javascript")
                                   for module in manifest["modules"]}}
        # A cached old page can still import the flat URL. ESM re-exports keep the
        # canonical module identity and resolve relative imports at its new URL.
        aliases = {old: new for old, new in manifest["aliases"].items() if new in entries}
        return raw, entries, aliases

    @property
    def entries(self):
        return self._registry[1]

    @property
    def aliases(self):
        return self._registry[2]

    def serve(self, handler, path):
        name = {"/": "display.html", "/wall": "display.html", "/control": "control.html", "/display": "display.html"}.get(path)
        if name and getattr(handler.server.app, "environment", None) == "development":
            # Checkout HTML/JS are already live reads. Adopt the matching allowlist on
            # page entry, not for every frame, without ever serving undeclared files.
            try:
                raw = (self.root / "manifest.json").read_bytes()
                if raw != self._registry[0]:
                    self._registry = self._registry_from(raw)
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                pass  # An incomplete save must not replace the last valid registry.
        _, entries, aliases = self._registry
        if name is None and path.startswith("/static/"):
            name = path.removeprefix("/static/")
        if name in aliases:
            target = json.dumps("/static/" + aliases[name])
            return handler.reply(200, f"export * from {target};\n".encode(), "text/javascript")
        asset = entries.get(name)
        if not asset or not asset[0].is_file():
            return handler.reply(404, {"error": "未找到"})
        file, mime = asset
        data = file.read_bytes()
        if mime == "video/mp4":
            return _send_video(handler, data)
        return handler.reply(200, data, mime)


def _send_video(handler, data):
    n = len(data)
    bounds = handler.headers.get("Range")
    headers = {"Accept-Ranges": "bytes"}
    if not bounds:
        return handler.reply(200, data, "video/mp4", headers)
    match = re.fullmatch(r"bytes=(\d{0,15})-(\d{0,15})", bounds)
    if match and any(match.groups()):
        start, end = match.groups()
        lo = int(start) if start else max(0, n - int(end))
        hi = min(n - 1, int(end)) if start and end else n - 1
        if lo <= hi:
            headers["Content-Range"] = f"bytes {lo}-{hi}/{n}"
            return handler.reply(206, data[lo:hi + 1], "video/mp4", headers)
    return handler.reply(416, b"", "video/mp4", {"Content-Range": f"bytes */{n}"})
