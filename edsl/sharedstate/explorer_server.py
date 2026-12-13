"""Loopback-only server for a single local EDSL explorer."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import secrets
import threading
import webbrowser

from .explorer import Explorer, EXAMPLES


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, data, status=200, mime="application/json"):
        if mime == "application/json":
            data = json.dumps(data, allow_nan=False, default=str)
        raw = data.encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        self.end_headers()
        self.wfile.write(raw)

    def allowed(self):
        return (
            self.headers.get("Host") == self.server.address
            and self.headers.get("Origin", self.server.origin) == self.server.origin
        )

    def do_GET(self):
        if not self.allowed():
            return self.send_error(403)
        for asset, mime in (
            ("", "text/html"),
            ("app.js", "text/javascript"),
            ("style.css", "text/css"),
        ):
            if self.path == self.server.prefix + asset:
                page = Path(__file__).with_name("explorer_assets") / (
                    asset or "index.html"
                )
                return self.respond(page.read_text(encoding="utf-8"), mime=mime)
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
            if not 0 < length <= 32_000_000:
                return self.send_error(413)
            data = json.loads(self.rfile.read(length))
            with self.server.lock:
                source = self.server.source
                if self.server.examples:
                    name = data.get("example") or self.server.example
                    if name not in self.server.examples:
                        self.server.examples[name] = Explorer.example(name)
                    source = self.server.examples[name]
                if data.get("export"):
                    from copy import copy
                    from .standalone import offline_html

                    source = copy(source)
                    if source.parallel:
                        page = offline_html(source)
                    else:
                        source.people = data.get("people")
                        page = offline_html(
                            source,
                            runs=[
                                {"events": data["events"], "position": data["position"]}
                            ],
                        )
                    return self.respond(page, mime="text/html")
                if data.get("info"):
                    result = source.info()
                    if self.server.examples:
                        result.update(examples=EXAMPLES, example=name)
                else:
                    result = source.simulate(
                        people=data.get("people"),
                        commands=data.get("commands"),
                        auto=data.get("auto", False),
                    )
            self.respond(result)
        except Exception as exc:
            self.respond({"error": str(exc) or type(exc).__name__}, 422)


class ExplorerServer(ThreadingHTTPServer):
    def __init__(self, source, port=0, example=None):
        self.source = source
        self.example = example
        self.examples = {example: source} if example else {}
        self.lock = threading.Lock()
        self.prefix = "/" + secrets.token_urlsafe(24) + "/"
        super().__init__(("127.0.0.1", port), Handler)
        self.address = f"127.0.0.1:{self.server_port}"
        self.origin = f"http://{self.address}"
        self.url = self.origin + self.prefix

    def close(self):
        self.shutdown()
        self.server_close()

    def __repr__(self):
        return f"EDSL explorer at {self.url}"


def explore(
    source, *, people=None, port=0, open_browser=True, example=None, output=None
):
    """Start an in-process explorer. The returned server has .url and .close()."""
    model = Explorer.example(example) if example else Explorer(source, people=people)
    if output:
        from .standalone import write_replay

        return write_replay(model, output)
    server = ExplorerServer(model, port, example)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    if open_browser:
        webbrowser.open(server.url)
    return server
