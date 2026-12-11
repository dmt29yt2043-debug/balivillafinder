"""Scope the optional loopback listener used by the authenticated hosting proxy."""
import hmac
import re
from urllib.parse import urlsplit
from preview_sync import PHOTO

WEB_APP_FILES = {
    "/app.webmanifest": "application/manifest+json",
    "/favicon.ico": "image/x-icon",
    "/apple-touch-icon.png": "image/png",
    "/scout-192.png": "image/png",
    "/scout-512.png": "image/png",
    "/scout-maskable-512.png": "image/png",
}

TOUCH_ICONS = {"/apple-touch-icon-precomposed.png": "apple-touch-icon.png"}
for size in (120,152,167,180):
    name=f"apple-touch-icon-{size}x{size}"
    file="apple-touch-icon.png" if size==180 else name+".png"
    for suffix in (".png","-precomposed.png"):
        TOUCH_ICONS["/"+name+suffix]=file
WEB_APP_FILES.update({path:"image/png" for path in TOUCH_ICONS})

ASSETS = frozenset(("/", "/area.html", "/search-area.png", "/scout-logo.svg", "/scout-mark.svg",
                    "/scout-icon.svg", "/whatsapp.svg", "/app.js", "/inbox.js", "/area.js",
                    "/area-view.js", "/progress.js", "/screenshot.js", "/style.css", "/area.css",
                    "/progress.css", "/scout.css"))
ACTIONS = frozenset(("start-run", "stop-run", "refresh-chats", "refresh-status", "update-schedule", "search-criteria",
                    "sources", "search-review", "favorite", "villa-status", "villa-detail", "villa-note", "dismiss-reply",
                    "suggest-reply", "compose-reply", "send-notes", "manual-reply", "review-offer", "reject", "watch-offers",
                    "request-viewing", "decision", "window", "travel", "propose", "resolve-pin",
                    "villa", "interest", "screenshot-import", "market-history", "attach", "export-chat"))

class MobileAccess:
    def __init__(self, origin, key):
        parsed=urlsplit(origin)
        if parsed.scheme!="https" or not parsed.hostname or parsed.username or parsed.password or origin!="https://"+parsed.netloc:
            raise ValueError("Для мобильного входа нужен HTTPS-адрес сайта без пути")
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,256}",key):
            raise ValueError("Нужен отдельный VILLA_PROXY_KEY для связи с хостингом")
        self.origin=origin
        self.host=parsed.netloc
        self.key=key

    def trusted(self, headers):
        return headers.get("Host")==self.host and hmac.compare_digest(headers.get("X-Scout-Proxy","").encode(), self.key.encode())

    def readable(self,path,query):
        if path in ASSETS or path in WEB_APP_FILES:return True
        if path in ("/api/state","/api/run-progress","/api/offers"):
            return query.get("mode",["work"])==["work"]
        return bool(PHOTO.fullmatch(path) or re.fullmatch(r"/(?:listing-maps/work/[a-f0-9]{24}|photos/work/[a-f0-9]{24}/\d+)",path))
