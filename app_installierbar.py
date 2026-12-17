"""Installable web app: manifest, service worker, icons, the small install script.

🔑 Added in 5.38.0. The pages can be put on a home screen / desktop and open without
browser chrome. Everything here is PUBLIC on purpose and carries no state and no mail
data: a browser fetches the manifest and the icons WITHOUT the session cookie, so a
page lock in front of them would make the app uninstallable (and a manifest that
answers 401 is simply not read). What is behind the lock stays behind it — the start
page of the app is `/post`, which brings its own login.

🔴 The service worker is a pass-through. Live mail data must never come from a cache,
so it does not cache anything; it exists because Chromium wants a fetch handler before
it offers the install prompt.
"""
import json
import os

PROG = os.path.dirname(os.path.abspath(__file__))
ICON_ORDNER = os.path.join(PROG, "app_icons")

# What a browser asks for. A fixed table — a request path never becomes a file name.
ICONS = {
    "/app-icons/icon-180.png": ("icon-180.png", "image/png"),
    "/app-icons/icon-192.png": ("icon-192.png", "image/png"),
    "/app-icons/icon-512.png": ("icon-512.png", "image/png"),
    "/app-icons/icon-maskable-512.png": ("icon-maskable-512.png", "image/png"),
    "/app-icons/favicon-16.png": ("favicon-16.png", "image/png"),
    "/app-icons/favicon-32.png": ("favicon-32.png", "image/png"),
    "/app-icons/icon.svg": ("postwache-icon.svg", "image/svg+xml"),
    "/favicon.ico": ("favicon.ico", "image/x-icon"),
}
SKRIPT_PFAD = "/app-installieren.js"
MANIFEST_PFAD = "/manifest.webmanifest"
SW_PFAD = "/sw.js"

GRUND = "#12100c"          # the night ground of the pages
APP_NAME = "Postwache"

SW_TEXT = """/* Postwache service worker: a pass-through. Nothing is cached - mail data is live. */
self.addEventListener('install', function(){ self.skipWaiting(); });
self.addEventListener('activate', function(e){ e.waitUntil(self.clients.claim()); });
self.addEventListener('fetch', function(e){
  if(e.request.mode === 'navigate'){ e.respondWith(fetch(e.request)); }
});
"""


def manifest(sprache: str = "de") -> dict:
    """The web app manifest. `display: standalone` is what makes a home-screen
    start look like an app; the icons are PNG (iOS ignores SVG)."""
    return {
        "id": "/post",
        "name": APP_NAME,
        "short_name": APP_NAME,
        "lang": sprache if sprache in ("de", "en", "es", "fr", "it") else "en",
        "start_url": "/post",
        "scope": "/",
        "display": "standalone",
        "orientation": "any",
        "background_color": GRUND,
        "theme_color": GRUND,
        "icons": [
            {"src": "/app-icons/icon-192.png", "sizes": "192x192",
             "type": "image/png", "purpose": "any"},
            {"src": "/app-icons/icon-512.png", "sizes": "512x512",
             "type": "image/png", "purpose": "any"},
            {"src": "/app-icons/icon-maskable-512.png", "sizes": "512x512",
             "type": "image/png", "purpose": "maskable"},
        ],
    }


def _lesen(pfad: str) -> bytes:
    with open(pfad, "rb") as fh:
        return fh.read()


def antwort(pfad: str, sprache: str = "de"):
    """(code, bytes, content-type, extra headers) for one of the app doors, or
    None when the path is none of them."""
    if pfad == MANIFEST_PFAD:
        return (200, json.dumps(manifest(sprache), ensure_ascii=False).encode("utf-8"),
                "application/manifest+json; charset=utf-8",
                [("Cache-Control", "no-cache")])
    if pfad == SW_PFAD:
        return (200, SW_TEXT.encode("utf-8"), "text/javascript; charset=utf-8",
                [("Cache-Control", "no-cache"), ("Service-Worker-Allowed", "/")])
    if pfad == SKRIPT_PFAD:
        try:
            return (200, _lesen(os.path.join(PROG, "app_installieren.js")),
                    "text/javascript; charset=utf-8", [("Cache-Control", "no-cache")])
        except OSError:
            return (404, b"", "text/plain; charset=utf-8", [])
    if pfad in ICONS:
        name, typ = ICONS[pfad]
        try:
            return (200, _lesen(os.path.join(ICON_ORDNER, name)), typ,
                    [("Cache-Control", "public, max-age=86400")])
        except OSError:
            return (404, b"", "text/plain; charset=utf-8", [])
    return None
