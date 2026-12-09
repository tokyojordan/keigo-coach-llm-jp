import argparse
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import webbrowser
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import coach
from .coach import AppError
from .demo import DemoService, load_demo_profiles
from .store import Store, default_data_dir

UUID_PATTERN = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
HOST_PATTERN = r"[a-z0-9.-]+(?::[0-9]{1,5})?"
MAX_JOBS = 4
ASSETS = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/strings.js": ("strings.js", "text/javascript"), "/style.css": ("style.css", "text/css")}


class Jobs:
    """A tab can reconnect to a long-running correction. Only completed results enter history."""
    def __init__(self, store):
        self.store = store
        self.lock = threading.Lock()
        self.running = set()
        self.failed = OrderedDict()

    def start(self, body):
        cid = body.get("id")
        if not isinstance(cid, str) or not re.fullmatch(UUID_PATTERN, cid):
            raise AppError("invalid_value")
        draft = coach.clean_text(body.get("draft"), coach.MAX_DRAFT, "invalid_draft", trim=False)
        subject = coach.clean_text(body.get("subject", ""), 300, "invalid_subject", required=False)
        level, language = body.get("level"), body.get("explanation")
        if not isinstance(level, str) or level not in coach.LEVELS or not isinstance(language, str) or language not in coach.LANGUAGES:
            raise AppError("invalid_value")
        with self.lock:
            if cid in self.running or cid in self.failed or self.store.entry(cid):
                return cid
            if len(self.running) >= MAX_JOBS:
                raise AppError("model_busy", 429)
            model = self.store.model(body.get("model"))
            self.running.add(cid)
            threading.Thread(target=self._run, args=(cid, model, draft, subject, level, language), daemon=True).start()
        return cid

    def _run(self, cid, model, draft, subject, level, language):
        error = None
        try:
            result = coach.correct(model, draft, subject, level, language)
            self.store.save_correction(cid, model["name"], level, subject, draft, result)
        except AppError as exc:
            error = exc.code
        except Exception:
            error = "server_error"
        finally:
            with self.lock:
                if error:
                    self.failed[cid] = error
                    if len(self.failed) > 128:
                        self.failed.popitem(last=False)
                self.running.discard(cid)

    def status(self, cid):
        with self.lock:
            if cid in self.running:
                return {"status": "running"}
            if cid in self.failed:
                return {"status": "failed", "error": self.failed[cid]}
        if self.store.entry(cid):
            return {"status": "done"}
        return {"status": "failed", "error": "interrupted"}


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port, store=None, *, demo=None, bind_host=None, public_host=None):
        if (store is None) == (demo is None):
            raise ValueError("Provide either store or demo.")
        listen = bind_host or ("0.0.0.0" if demo else "127.0.0.1")
        super().__init__((listen, port), Handler)
        self.store = store
        self.demo = demo
        self.jobs = None if demo else Jobs(store)
        self.token = None if demo else secrets.token_urlsafe(24)
        self.cookie = f"keigo_session_{self.server_port}"
        self.public_host = (public_host or "").strip().lower() or None
        self.hosts = None if demo else {f"{host}:{self.server_port}" for host in ("localhost", "127.0.0.1")}


class Handler(BaseHTTPRequestHandler):
    timeout = 30

    def log_message(self, *args):
        pass  # URLs can contain private history search terms and startup tokens.

    def send_redirect(self, location, cookie=None):
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()

    def authorized(self):
        prefix = self.server.cookie + "="
        for header in self.headers.get_all("Cookie") or ():
            for item in header.split(";"):
                item = item.strip()
                if item.startswith(prefix) and secrets.compare_digest(item[len(prefix):], self.server.token):
                    return True
        return False

    def send_content(self, status, data, mime):
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if self.server.demo:
            self.send_header("X-Robots-Tag", "noindex, nofollow")
            if self._proto() == "https":
                self.send_header("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; "
                         "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
                         "base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, value, status=200):
        self.send_content(status, json.dumps(value, ensure_ascii=False).encode("utf-8"), "application/json")

    def body(self):
        if self.headers.get_content_type() != "application/json":
            raise AppError("invalid_value", 415)
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 < length <= 128_000:
            raise AppError("invalid_value", 400)
        value = json.loads(self.rfile.read(length))
        if not isinstance(value, dict):
            raise AppError("invalid_value")
        return value

    def _proto(self):
        forwarded = self.headers.get("X-Forwarded-Proto", "").split(",", 1)[0].strip().lower()
        return forwarded if forwarded in {"http", "https"} else "http"

    def _client_ip(self):
        forwarded = self.headers.get("X-Forwarded-For", "")
        if forwarded:
            parts = [p.strip() for p in forwarded.split(",") if p.strip()]
            if parts:
                return parts[-1]
        return self.client_address[0]

    def _validate_origin(self):
        host = self.headers.get("Host", "").strip().lower()
        origin = self.headers.get("Origin")
        fetch_site = self.headers.get("Sec-Fetch-Site")
        if fetch_site not in (None, "same-origin", "none"):
            raise AppError("invalid_origin", 403)
        if self.server.demo:
            if not re.fullmatch(HOST_PATTERN, host):
                raise AppError("invalid_origin", 403)
            if self.server.public_host and host != self.server.public_host:
                raise AppError("invalid_origin", 403)
            expected = f"{self._proto()}://{host}"
            if origin and origin.lower() != expected:
                raise AppError("invalid_origin", 403)
        else:
            if host not in self.server.hosts or (origin and origin != "http://" + host):
                raise AppError("invalid_origin", 403)

    def handle_request(self):
        try:
            self._validate_origin()
            self.route()
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except AppError as exc:
            self.send_json({"error": exc.code}, exc.status)
        except (ValueError, UnicodeError):
            self.send_json({"error": "invalid_value"}, 400)
        except (OSError, sqlite3.Error):
            self.send_json({"error": "server_error"}, 500)

    do_GET = do_POST = do_DELETE = handle_request

    def route(self):
        parsed = urlsplit(self.path)
        path, method, store = parsed.path, self.command, self.server.store
        if self.server.demo:
            if method == "GET" and path in ASSETS:
                name, mime = ASSETS[path]
                self.send_content(200, files("keigo_desk").joinpath("static", name).read_bytes(), mime)
            elif method == "GET" and path in {"/health", "/healthz"}:
                self.send_json({"ok": True})
            elif method == "GET" and path == "/api/state":
                self.send_json(self.server.demo.public_state())
            elif method == "POST" and path == "/api/corrections":
                self.send_json(self.server.demo.correct(self._client_ip(), self.body()))
            else:
                raise AppError("not_found", 404)
            return
        if method == "GET" and path == "/" and parsed.query:
            params = parse_qs(parsed.query, keep_blank_values=True)
            if "token" in params:
                given = params["token"][0]
                cookie = (f"{self.server.cookie}={self.server.token}; HttpOnly; SameSite=Strict; Path=/"
                          if secrets.compare_digest(given, self.server.token) else None)
                self.send_redirect("/", cookie)
                return
        if method == "GET" and path in ASSETS:
            name, mime = ASSETS[path]
            self.send_content(200, files("keigo_desk").joinpath("static", name).read_bytes(), mime)
            return
        if not self.authorized():
            raise AppError("unauthorized", 401)
        if method == "GET" and path == "/api/state":
            self.send_json(store.state())
        elif method == "POST" and path == "/api/preferences":
            store.preferences(self.body())
            self.send_json({"ok": True})
        elif method == "POST" and path == "/api/models":
            self.send_json({"id": store.save_model(self.body())}, 201)
        elif (m := re.fullmatch(r"/api/models/([0-9]{1,15})", path)) and method in ("POST", "DELETE"):
            mid = int(m[1])
            if method == "DELETE":
                store.delete_model(mid)
            else:
                store.save_model(self.body(), mid)
            self.send_json({"ok": True})
        elif method == "POST" and path == "/api/corrections":
            self.send_json({"id": self.server.jobs.start(self.body())}, 202)
        elif method == "GET" and (m := re.fullmatch(f"/api/jobs/({UUID_PATTERN})", path)):
            self.send_json(self.server.jobs.status(m[1]))
        elif method == "GET" and path == "/api/history":
            query = parse_qs(parsed.query)
            self.send_json(store.history(query.get("q", [""])[0], recent=query.get("recent") == ["1"]))
        elif (m := re.fullmatch(f"/api/history/({UUID_PATTERN})", path)) and method in ("GET", "DELETE"):
            if method == "DELETE":
                store.delete_entry(m[1])
                self.send_json({"ok": True})
            else:
                item = store.entry(m[1])
                if item is None:
                    raise AppError("missing_entry", 404)
                item["diff"] = coach.diff_ops(item["original"], item["corrected"])
                self.send_json(item)
        else:
            raise AppError("not_found", 404)


def main():
    env_demo = os.environ.get("KEIGO_PUBLIC_DEMO", "").strip().lower() in {"1", "true", "yes"}
    default_port = int(os.environ.get("PORT", "8080")) if env_demo else 8731
    parser = argparse.ArgumentParser(description="Keigo Coach · 敬語コーチ")
    parser.add_argument("--port", type=int, default=default_port, help="port / ポート")
    parser.add_argument("--host", default=None, help="bind address (public demo only)")
    parser.add_argument("--data-dir", type=Path, default=default_data_dir(), help="local data folder / 保存先")
    parser.add_argument("--no-browser", action="store_true", help="print the URL only / URL のみ表示")
    parser.add_argument("--public-demo", action="store_true", default=env_demo,
                        help="run stateless public demo with server-side model secrets and browser-only history")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("Invalid port / ポート番号を確認してください")
    if args.public_demo:
        try:
            rate = int(os.environ.get("DEMO_RATE_LIMIT", "15"))
            demo = DemoService(load_demo_profiles(), rate_limit=rate)
            server = Server(args.port, demo=demo, bind_host=args.host or "0.0.0.0",
                            public_host=os.environ.get("PUBLIC_HOST"))
        except (ValueError, AppError, OSError) as exc:
            print(f"Could not start Keigo Coach public demo: {exc}", file=sys.stderr)
            return 1
        print(f"Keigo Coach public demo listening on http://{server.server_address[0]}:{server.server_port}/",
              flush=True)
        with server:
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
        return 0
    try:
        store = Store(args.data_dir)
        server = Server(args.port, store)
    except (sqlite3.Error, OSError) as exc:
        print(f"Could not start Keigo Coach / 起動できませんでした。 {exc}", file=sys.stderr)
        return 1
    url = f"http://127.0.0.1:{server.server_port}/?token={server.token}"
    print(f"Keigo Coach · 敬語コーチ   {url}\nCtrl+C to quit / Ctrl+C で終了", flush=True)
    if not args.no_browser:
        threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
    with server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0
