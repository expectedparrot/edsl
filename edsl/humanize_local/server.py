"""Loopback-only HTTP server for ``ep humanize serve-local``.

Pages use Coopr's pinned respondent renderer, the one offline interviews use, so
questions look and behave as they do for respondents. Each question's hook is
served as its own script, which lets the Content-Security-Policy forbid
``eval``-style code and cross-origin fetches while allowing cdnjs libraries.
"""

from __future__ import annotations

import base64
import gzip
import json
import re
import secrets
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

from .session import LocalHumanizeRun, LocalRunError

ASSETS = Path(__file__).with_name("assets")
CDNJS = "https://cdnjs.cloudflare.com"
CSP = "; ".join(
    [
        "default-src 'self'",
        f"script-src 'self' {CDNJS}",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob: https:",
        "media-src 'self' data: blob: https:",
        "font-src 'self' data:",
        "connect-src 'self'",
        "frame-ancestors 'none'",
        "base-uri 'none'",
        "form-action 'none'",
    ]
)


def hook_script(name: str, hooks: dict[str, str]) -> str:
    """Wrap each hook body as a function, registered for the page to call."""
    parts = [f"window.__epHooks = window.__epHooks || {{}};\nwindow.__epHooks[{json.dumps(name)}] = {{"]
    for event, body in hooks.items():
        parts.append(f"{json.dumps(event)}: function (context, ep) {{\n{body}\n}},")
    parts.append("};\n")
    return "\n".join(parts)


def renderer_assets() -> tuple[str, str]:
    from edsl.surveys.offline.renderer import load_renderer

    assets = load_renderer()
    script = gzip.decompress(assets["app.respond.js.gz"]).decode()
    styles = gzip.decompress(assets["app.respond.css.gz"]).decode()
    font = base64.b64encode(assets["app.jakarta.ttf"]).decode()
    license_text = assets["app.jakarta.LICENSE"].decode("utf-8")
    styles += (
        f"/* {license_text} */\n@font-face{{font-family:'Plus Jakarta Sans';font-weight:200 800;"
        f"src:url(data:font/ttf;base64,{font}) format('truetype')}}"
    )
    return script, styles


class Handler(BaseHTTPRequestHandler):
    server: "LocalServer"

    def log_message(self, *args):
        pass

    def respond(self, data, status=200, mime="application/json"):
        if mime == "application/json":
            data = json.dumps(data, allow_nan=False, default=str)
        raw = data.encode() if isinstance(data, str) else data
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        self.end_headers()
        self.wfile.write(raw)

    def allowed(self):
        return (
            self.headers.get("Host") == self.server.address
            and self.headers.get("Origin", self.server.origin) == self.server.origin
        )

    def do_GET(self):
        if not self.allowed() or not self.path.startswith(self.server.prefix):
            return self.send_error(403)
        path = self.path[len(self.server.prefix):].split("?", 1)[0]
        static = {
            "": ("page.html", "text/html"),
            "page.js": ("page.js", "text/javascript"),
            "page.css": ("page.css", "text/css"),
        }
        if path in static:
            name, mime = static[path]
            return self.respond((ASSETS / name).read_text(encoding="utf-8"), mime=mime)
        if path == "renderer.js":
            return self.respond(self.server.renderer[0], mime="text/javascript")
        if path == "renderer.css":
            return self.respond(self.server.renderer[1], mime="text/css")
        match = re.fullmatch(r"hooks/([^/]+)\.js", unquote(path))
        if match and match.group(1) in self.server.run.survey.question_names:
            name = match.group(1)
            return self.respond(hook_script(name, self.server.run.hooks(name)), mime="text/javascript")
        self.send_error(404)

    def do_POST(self):
        if (
            not self.allowed()
            or self.path != self.server.prefix + "api"
            or self.headers.get_content_type() != "application/json"
        ):
            return self.send_error(403)
        try:
            length = int(self.headers["Content-Length"])
            if not 0 < length <= 8_000_000:
                return self.send_error(413)
            data = json.loads(self.rfile.read(length))
            run = self.server.run
            action = data.get("action")
            if action == "start":
                result = run.start()
            elif action == "page":
                result = run.page(data["response_uuid"])
            elif action == "submit":
                result = run.submit(
                    data["response_uuid"], data["question_name"], data.get("value"),
                    skip=bool(data.get("skip")),
                )
            elif action == "log":
                result = run.log(data["response_uuid"], data["question_name"], data.get("events") or [],
                                 client_dropped=data.get("client_dropped") or 0)
            elif action == "events":
                result = {"events": run.events(data["response_uuid"])}
            elif action == "version":
                result = self.server.watcher.check() if self.server.watcher else {"version": 0, "changed": []}
            elif action == "describe":
                result = run.describe() | {"state": run.state_views()}
            else:
                return self.respond({"error": f"unknown action {action!r}"}, 400)
            self.respond(result)
        except LocalRunError as exc:
            self.respond({"error": str(exc)}, 409)
        except Exception as exc:  # keep the dev loop alive; show the error in the page
            self.respond({"error": f"{type(exc).__name__}: {exc}"}, 500)


class Watcher:
    """Notices edits to the survey's files. Schema edits are reloaded; scripts are
    read on each request anyway; a changed survey needs a restart."""

    def __init__(self, run: LocalHumanizeRun, *, survey=None, schema=None, scripts=(), load_schema=None):
        self.run, self.load_schema = run, load_schema
        self.files = {}
        for kind, path in [("survey", survey), ("schema", schema)] + [("script", p) for p in scripts]:
            if path:
                self.files[Path(path)] = kind
        self.mtimes = {path: self._mtime(path) for path in self.files}
        self.version, self.notes = 0, []
        self.lock = threading.Lock()

    @staticmethod
    def _mtime(path):
        try:
            return path.stat().st_mtime_ns
        except OSError:
            return None

    def check(self) -> dict:
        with self.lock:
            changed = [p for p in self.files if self._mtime(p) != self.mtimes[p]]
            for path in changed:
                self.mtimes[path] = self._mtime(path)
                kind = self.files[path]
                note = {"path": str(path), "kind": kind}
                if kind == "schema" and self.load_schema:
                    try:
                        self.run.reload_schema(self.load_schema())
                        note["reloaded"] = True
                    except Exception as exc:
                        note["error"] = f"Kept the previous schema: {exc}"
                elif kind == "survey":
                    note["error"] = "The survey file changed. Restart serve-local to use it."
                self.notes.append(note)
                self.version += 1  # one per note: the page shows as many as the version grew
            return {"version": self.version, "changed": self.notes[-10:]}


class LocalServer(ThreadingHTTPServer):
    daemon_threads = False

    def get_request(self):
        # Bound idle connections so they cannot hold shutdown open.
        connection, address = super().get_request()
        connection.settimeout(10)
        return connection, address

    def shutdown(self):
        super().shutdown()
        # ThreadingMixIn joins non-daemon handlers here before Results export.
        self.server_close()

    def __init__(self, run: LocalHumanizeRun, port: int = 0, watcher: "Watcher | None" = None):
        super().__init__(("127.0.0.1", port), Handler)
        self.run = run
        self.watcher = watcher
        self.renderer = renderer_assets()
        host, actual_port = self.server_address[:2]
        self.address = f"{host}:{actual_port}"
        self.origin = f"http://{self.address}"
        self.prefix = f"/{secrets.token_urlsafe(16)}/"
        self.url = self.origin + self.prefix


def serve(run: LocalHumanizeRun, *, port: int = 0, open_browser: bool = True,
          watcher: "Watcher | None" = None) -> LocalServer:
    """Start the server on a background thread and return it."""
    server = LocalServer(run, port, watcher)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    if open_browser:
        webbrowser.open(server.url)
    return server
