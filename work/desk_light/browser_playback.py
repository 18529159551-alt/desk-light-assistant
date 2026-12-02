import contextlib
import json
import math
import re
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BROWSER_EXES = {
    "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "opera_gx.exe",
    "vivaldi.exe", "yandex.exe", "chromium.exe",
}
EXTENSION_ORIGIN = "chrome-extension://egmpelpjkbdfkgigajlbkegbfpkckfcj"
ADDRESS = ("127.0.0.1", 39864)
URL_PATH = "/v1/playback"
STATUS_PATH = "/v1/status"
WATCH_PATH = "/v1/status?wait=1"
WATCH_SECONDS = 15
EXPIRY_SECONDS = 3
EDGE_TAB_COUNT_SUFFIX = re.compile(r" (?:和另外\s*\d+\s*个页面|and \d+ more (?:pages?|tabs?))(?: - .*)?")


@dataclass(frozen=True)
class BrowserPlayback:
    title: str
    media_title: str
    duration_seconds: float
    received: float
    context: str = ""


class _LocalServer(ThreadingHTTPServer):
    # On Windows the HTTPServer default can let two listeners bind the same port.
    allow_reuse_address = False


class BrowserActivity:
    def __init__(self):
        self.server = None
        self.samples = {}
        self.lock = threading.Lock()
        self.disabled = threading.Event()
        self.disabled.set()

    def set_enabled(self, enabled):
        with self.lock:
            if enabled and self.disabled.is_set():
                self.disabled = threading.Event()
            elif not enabled:
                self.disabled.set()
                self.samples.clear()

    def enabled(self, wait=False):
        with self.lock:
            disabled = self.disabled
        return not disabled.wait(WATCH_SECONDS if wait else 0)

    def receive(self, data):
        if not isinstance(data, dict):
            return False
        browser = data.get("browser")
        title = data.get("title")
        media_title = data.get("mediaTitle")
        context = data.get("context", "")
        seconds = data.get("duration")
        if (browser not in ("chrome.exe", "msedge.exe") or not isinstance(title, str)
                or not title.strip() or len(title) > 200 or not isinstance(media_title, str)
                or len(media_title) > 300 or not isinstance(context, str) or len(context) > 600
                or type(seconds) not in (int, float)
                or not 0 <= seconds <= 7 * 24 * 3600 or not math.isfinite(seconds)):
            return False
        with self.lock:
            if self.disabled.is_set():
                return False
            self.samples[browser] = BrowserPlayback(title, media_title, seconds, time.monotonic(), context)
        return True

    def active(self, browser, title):
        with self.lock:
            sample = self.samples.get(browser)
            if sample and sample.duration_seconds and time.monotonic() - sample.received <= EXPIRY_SECONDS:
                title = title[:200].casefold()
                if title.startswith(sample.title.casefold()):
                    suffix = title[len(sample.title):]
                    if (not suffix or suffix.startswith(" - ")
                            or browser == "msedge.exe" and EDGE_TAB_COUNT_SUFFIX.fullmatch(suffix)):
                        return sample
        return None

    def start(self):
        if self.server:
            return
        observer = self

        class Handler(BaseHTTPRequestHandler):
            def setup(self):
                self.request.settimeout(0.5)
                super().setup()

            def log_message(self, *_):
                pass

            def reply(self, status, allow=False):
                self.send_response(status)
                if allow:
                    self.send_header("Access-Control-Allow-Origin", EXTENSION_ORIGIN)
                    self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
                    self.send_header("Access-Control-Allow-Headers", "Content-Type")
                    if self.headers.get("Access-Control-Request-Private-Network") == "true":
                        self.send_header("Access-Control-Allow-Private-Network", "true")
                self.end_headers()

            def allowed(self):
                return (self.path in (URL_PATH, STATUS_PATH, WATCH_PATH)
                        and self.headers.get("Origin") == EXTENSION_ORIGIN
                        and self.headers.get("Host") == f"{ADDRESS[0]}:{self.server.server_port}")

            def do_OPTIONS(self):
                allowed = self.allowed()
                self.reply(204 if allowed else 403, allow=allowed)

            def do_POST(self):
                if not self.allowed():
                    self.reply(403)
                    return
                if self.path in (STATUS_PATH, WATCH_PATH):
                    enabled = observer.enabled(wait=self.path == WATCH_PATH)
                    with contextlib.suppress(OSError):
                        self.reply(204 if enabled else 409, allow=True)
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= 4096 or self.headers.get_content_type() != "application/json":
                        raise ValueError("Unexpected playback data")
                    valid = observer.receive(json.loads(self.rfile.read(length)))
                except (ValueError, OSError, RecursionError):
                    valid = False
                self.reply(204 if valid else 400, allow=True)

        try:
            self.server = _LocalServer(ADDRESS, Handler)
        except OSError:
            return
        threading.Thread(target=self.server.serve_forever, name="browser-playback", daemon=True).start()

    def close(self):
        self.set_enabled(False)
        if self.server:
            with contextlib.suppress(OSError):
                self.server.shutdown()
                self.server.server_close()
            self.server = None
