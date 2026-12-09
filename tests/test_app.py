"""Exercise the local app over HTTP with a small, isolated chat endpoint."""
import io
import json
import os
import stat
import tempfile
import threading
import time
import unittest
import uuid
import zipfile
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from keigo_desk.coach import AppError, DEFAULT_MODEL, completion_url, diff_ops, is_loopback, parse_answer
from keigo_desk.demo import DemoService, NVIDIA_DEFAULT_MODEL, load_demo_profiles
from keigo_desk.server import MAX_JOBS, Server
from keigo_desk.store import Store
from scripts.package import build as build_package


def answer():
    return {"corrected": "資料をご確認ください。\n", "changes": [
        {"before": "見て", "after": "ご確認", "reason": {"en": "Use a polite request.", "ja": "丁寧な依頼にします。"}}],
        "advice": [{"en": "Match the request to your reader.", "ja": "相手に合わせて依頼しましょう。"}]}


@contextmanager
def serving(server):
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)


class Endpoint(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.received.append((self.path, self.headers.get("Authorization"), body))
        self.server.gate.wait(3)
        self.send_response(self.server.code)
        self.end_headers()
        self.wfile.write(json.dumps(self.server.reply).encode())


class _NoFollow(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_LOCAL_OPENER = build_opener(ProxyHandler({}), _NoFollow())


def call(url, method="GET", data=None, headers=None):
    req_headers = {"Content-Type": "application/json"} if data is not None else {}
    if headers:
        req_headers.update(headers)
    req = Request(url, method=method, data=None if data is None else json.dumps(data).encode(),
                  headers=req_headers)
    try:
        response = _LOCAL_OPENER.open(req, timeout=5)
    except HTTPError as exc:
        response = exc
    with response:
        raw = response.read()
        return response.status, (json.loads(raw) if raw else None), response.headers


def login_headers(url, server):
    status, _, headers = call(f"{url}/?token={server.token}")
    assert status == 303 and headers.get("Location") == "/"
    set_cookie = headers.get("Set-Cookie", "")
    assert "HttpOnly" in set_cookie and "SameSite=Strict" in set_cookie
    return {"Cookie": set_cookie.split(";", 1)[0]}


class AppTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.store = Store(self.directory)
        self.server = Server(0, self.store)
        self.app_context = serving(self.server)
        self.url = self.app_context.__enter__()
        self.addCleanup(lambda: self.app_context.__exit__(None, None, None))
        self.cookies = login_headers(self.url, self.server)
        self.provider = ThreadingHTTPServer(("127.0.0.1", 0), Endpoint)
        self.provider.received = []
        self.provider.code = 200
        self.provider.gate = threading.Event()
        self.provider.gate.set()
        self.provider.reply = {"choices": [{"message": {"reasoning_content": "private reasoning",
                                                        "content": json.dumps(answer(), ensure_ascii=False)}}]}
        self.endpoint_context = serving(self.provider)
        self.endpoint = self.endpoint_context.__enter__()
        self.addCleanup(lambda: self.endpoint_context.__exit__(None, None, None))

    def api(self, path, method="GET", data=None, headers=None):
        merged = dict(self.cookies)
        if headers:
            merged.update(headers)
        status, payload, _ = call(self.url + "/api/" + path, method, data, merged)
        return status, payload

    def add_profile(self):
        status, model = self.api("models", "POST", {"name": "fixture-model", "endpoint": self.endpoint + "/v1",
                                                    "api_key": "fixture-key"})
        self.assertEqual(status, 201)
        return model["id"]

    def draft(self, model, level="customer", language="en"):
        return {"id": str(uuid.uuid4()), "model": model, "draft": "資料を見てください。\n",
                "subject": "資料", "level": level, "explanation": language}

    def finish(self, cid):
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            status, job = self.api("jobs/" + cid)
            self.assertEqual(status, 200)
            if job["status"] != "running":
                return job
            time.sleep(.01)
        self.fail("correction did not finish")

    def test_clean_defaults_and_empty_history(self):
        status, state = self.api("state")
        self.assertEqual(status, 200)
        self.assertEqual([m["name"] for m in state["models"]], [DEFAULT_MODEL])
        self.assertEqual(state["preferences"]["ui"], "en")
        self.assertEqual(state["preferences"]["explanation"], "en")
        self.assertEqual(self.api("history"), (200, []))
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(self.store.path.stat().st_mode), 0o600)

    def test_profiles_key_lifecycle_and_active_model(self):
        mid = self.add_profile()
        path = f"models/{mid}"
        state = self.api("state")[1]
        self.assertNotIn("fixture-key", json.dumps(state))
        self.assertEqual(state["preferences"]["active_model"], mid)
        self.assertTrue(state["models"][-1]["has_key"])
        self.api(path, "POST", {"name": "renamed", "endpoint": self.endpoint + "/v1/chat/completions"})
        self.assertEqual(self.store.model(mid)["api_key"], "fixture-key")
        self.api(path, "POST", {"name": "renamed", "endpoint": self.endpoint + "/other/v1"})
        self.assertFalse(self.store.model(mid)["api_key"])
        self.api(path, "POST", {"name": "renamed", "endpoint": self.endpoint, "api_key": "replacement"})
        self.api(path, "POST", {"name": "renamed", "endpoint": self.endpoint, "api_key": ""})
        self.assertFalse(self.store.model(mid)["api_key"])
        self.assertEqual(self.api(path, "DELETE")[0], 200)
        self.assertEqual(self.api("state")[1]["preferences"]["active_model"], 1)
        self.api("models/1", "DELETE")
        self.assertEqual(Store(self.directory).state()["models"], [])

    def test_correction_history_offline_after_restart(self):
        model = self.add_profile()
        body = self.draft(model, "friendly", "ja")
        self.assertEqual(self.api("corrections", "POST", body), (202, {"id": body["id"]}))
        self.assertEqual(self.finish(body["id"]), {"status": "done"})
        path, auth, sent = self.provider.received[0]
        self.assertEqual((path, auth, sent["model"]), ("/v1/chat/completions", "Bearer fixture-key", "fixture-model"))
        self.assertIn("established customer", sent["messages"][0]["content"])
        self.assertIn("changes in Japanese", sent["messages"][0]["content"])
        self.assertEqual(json.loads(sent["messages"][1]["content"])["draft"], body["draft"])
        self.assertEqual(self.api("history?q=%E7%A2%BA%E8%AA%8D")[1][0]["id"], body["id"])
        self.assertEqual(self.api("history?q=unmatched")[1], [])
        self.api("preferences", "POST", {"ui": "ja", "explanation": "en", "level": "colleague"})
        self.api(f"models/{model}", "DELETE")
        # A fresh app instance can read the full record after its endpoint is gone.
        self.provider.shutdown()
        restarted_server = Server(0, Store(self.directory))
        with serving(restarted_server) as restarted:
            auth = login_headers(restarted, restarted_server)
            prefs = call(restarted + "/api/state", headers=auth)[1]["preferences"]
            self.assertEqual((prefs["ui"], prefs["explanation"], prefs["level"]), ("ja", "en", "colleague"))
            _, saved, _ = call(restarted + "/api/history/" + body["id"], headers=auth)
            self.assertEqual((saved["original"], saved["corrected"]), (body["draft"], answer()["corrected"]))
            self.assertEqual(saved["changes"], answer()["changes"])
            self.assertEqual(saved["advice"], answer()["advice"])
            self.assertEqual(saved["model"], "fixture-model")
            self.assertEqual("".join(op["a"] for op in saved["diff"]), saved["original"])
            self.assertEqual("".join(op["b"] for op in saved["diff"]), saved["corrected"])
            self.assertNotIn("fixture-key", json.dumps(saved))
            self.assertEqual(call(restarted + "/api/history/" + body["id"], "DELETE", headers=auth)[0], 200)
            self.assertEqual(call(restarted + "/api/history", headers=auth)[1], [])

    def test_retries_share_one_job_but_new_pass_gets_new_history(self):
        mid = self.add_profile()
        self.provider.gate.clear()
        body = self.draft(mid)
        for _ in range(2):
            self.api("corrections", "POST", body)
        self.assertEqual(self.api("jobs/" + body["id"])[1]["status"], "running")
        self.provider.gate.set()
        self.assertEqual(self.finish(body["id"]), {"status": "done"})
        self.api("corrections", "POST", body)
        self.assertEqual(len(self.provider.received), 1)
        for level in ("colleague", "friendly"):
            next_pass = self.draft(mid, level)
            self.api("corrections", "POST", next_pass)
            self.assertEqual(self.finish(next_pass["id"]), {"status": "done"})
        self.assertEqual(len(self.api("history")[1]), 3)
        self.assertEqual(len({r[2]["messages"][0]["content"] for r in self.provider.received}), 3)

    def test_invalid_model_output_is_never_saved(self):
        self.provider.reply["choices"][0]["message"]["content"] = '{"corrected":"文","changes":[{"before":"a","after":"文","reason":{"en":"x"}}],"advice":[]}'
        body = self.draft(self.add_profile())
        self.api("corrections", "POST", body)
        self.assertEqual(self.finish(body["id"]), {"status": "failed", "error": "invalid_answer"})
        self.assertEqual(self.api("history")[1], [])

    def test_failed_endpoint_returns_actionable_error(self):
        self.provider.code = 401
        self.provider.reply = {"error": "fixture-key"}
        body = self.draft(self.add_profile())
        self.api("corrections", "POST", body)
        self.assertEqual(self.finish(body["id"]), {"status": "failed", "error": "model_auth"})
        self.assertEqual(self.api("history")[1], [])

    def test_rejects_unsupported_preferences_and_blank_draft(self):
        self.assertEqual(self.api("preferences", "POST", {"ui": "fr"})[0], 400)
        self.assertEqual(self.api("preferences", "POST", {"explanation": "xx"})[0], 400)
        self.assertEqual(self.api("preferences", "POST", {"level": "other"})[0], 400)
        body = dict(self.draft(1), draft="  \n")
        self.assertEqual(self.api("corrections", "POST", body), (400, {"error": "invalid_draft"}))
        self.assertEqual(self.api("jobs/" + body["id"])[1]["error"], "interrupted")

    def test_launch_token_cookie_and_cross_origin_guards(self):
        self.assertEqual(call(self.url + "/api/state")[:2], (401, {"error": "unauthorized"}))
        self.assertEqual(call(self.url + "/api/history")[:2], (401, {"error": "unauthorized"}))
        self.assertEqual(call(self.url + "/api/models", "POST", {"name": "m", "endpoint": self.endpoint})[:2],
                         (401, {"error": "unauthorized"}))
        status, _, headers = call(self.url + "/?token=wrong")
        self.assertEqual(status, 303)
        self.assertIsNone(headers.get("Set-Cookie"))
        # Malformed sibling localhost cookies must not break session parsing.
        noisy = {"Cookie": f'other={{"a":1}}; {self.cookies["Cookie"]}'}
        self.assertEqual(call(self.url + "/api/state", headers=noisy)[0], 200)
        for bad in [{"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"},
                    {"Origin": "http://evil.example"}, {"Host": "evil.example"}]:
            self.assertEqual(self.api("state", headers=bad), (403, {"error": "invalid_origin"}))

    def test_loopback_endpoints_bypass_http_proxy(self):
        mid = self.add_profile()
        body = self.draft(mid)
        with patch.dict(os.environ, {"http_proxy": "http://127.0.0.1:1", "HTTP_PROXY": "http://127.0.0.1:1"}, clear=False):
            os.environ.pop("no_proxy", None)
            os.environ.pop("NO_PROXY", None)
            self.assertEqual(self.api("corrections", "POST", body), (202, {"id": body["id"]}))
            self.assertEqual(self.finish(body["id"]), {"status": "done"})

    def test_concurrent_job_cap(self):
        mid = self.add_profile()
        self.provider.gate.clear()
        started = [self.draft(mid) for _ in range(MAX_JOBS)]
        for job in started:
            self.assertEqual(self.api("corrections", "POST", job)[0], 202)
        extra = self.draft(mid)
        self.assertEqual(self.api("corrections", "POST", extra), (429, {"error": "model_busy"}))
        self.provider.gate.set()
        for job in started:
            self.assertEqual(self.finish(job["id"]), {"status": "done"})

    @unittest.skipUnless(os.name == "posix", "POSIX file mode semantics")
    def test_tightens_existing_data_dir_and_sqlite_permissions(self):
        restored = self.directory / "restored"
        restored.mkdir(mode=0o755)
        os.chmod(restored, 0o755)
        db_file = restored / "coach.sqlite3"
        wal_file = restored / "coach.sqlite3-wal"
        db_file.write_bytes(b"")
        wal_file.write_bytes(b"")
        os.chmod(db_file, 0o644)
        os.chmod(wal_file, 0o644)
        Store(restored)
        self.assertEqual(stat.S_IMODE(restored.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(db_file.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(wal_file.stat().st_mode), 0o600)


class ProtocolTests(unittest.TestCase):
    def test_base_and_complete_urls(self):
        for addr in ["http://localhost:8000", "http://localhost:8000/", "http://localhost:8000/v1",
                     "http://localhost:8000/v1/", "http://localhost:8000/v1/chat/completions/"]:
            self.assertEqual(completion_url(addr), "http://localhost:8000/v1/chat/completions")
        self.assertEqual(completion_url("https://example.org/api/v1?version=1"),
                         "https://example.org/api/v1/chat/completions?version=1")
        for addr in ["relative/v1", "file:///local", "http://example.org:88888", "http://user:pw@example.org"]:
            with self.subTest(addr=addr), self.assertRaises(AppError):
                completion_url(addr)
        for local in ["http://127.0.0.1:8000/v1", "http://localhost:8000/v1", "http://sub.localhost:8000/v1",
                      "http://[::1]:8000/v1"]:
            self.assertTrue(is_loopback(local))
        self.assertFalse(is_loopback("https://example.org/v1"))

    def test_package_archive_permissions_and_gitignore(self):
        with tempfile.TemporaryDirectory() as tmp:
            built = build_package(Path(tmp))
            with zipfile.ZipFile(built) as outer:
                names = set(outer.namelist())
                self.assertIn("Keigo-Coach/source/.gitignore", names)
                for info in outer.infolist():
                    self.assertEqual(info.extra, b"")
                    mode = stat.S_IMODE(info.external_attr >> 16)
                    self.assertEqual(mode & 0o022, 0, info.filename)
                    expected = 0o755 if info.filename in {"Keigo-Coach/Keigo-Coach.pyz",
                                                          "Keigo-Coach/Start Keigo Coach.command"} else 0o644
                    self.assertEqual(mode, expected, info.filename)
                with zipfile.ZipFile(io.BytesIO(outer.read("Keigo-Coach/Keigo-Coach.pyz"))) as inner:
                    for info in inner.infolist():
                        self.assertEqual(info.extra, b"")
                        self.assertEqual(stat.S_IMODE(info.external_attr >> 16) & 0o022, 0, info.filename)

    def test_reasoning_wrappers_and_fenced_json(self):
        data = json.dumps(answer(), ensure_ascii=False)
        for output in [data, f"```json\n{data}\n```", f"Here is the result:\n```json\n{data}\n```",
                       f"<think>scratchpad {{}}</think>\n{data}",
                       f"<|channel|>analysis<|message|>scratchpad<|end|><|start|>assistant<|channel|>final<|message|>{data}<|return|>"]:
            self.assertEqual(parse_answer(output), answer())
        with self.assertRaises(AppError):
            parse_answer("<think>unfinished " + data)

    def test_diff_reconstructs_japanese_and_line_breaks(self):
        for before, after in [("送る。\n", "お送りします。\n"), ("", "敬語"), ("原文", ""),
                              ("ご確認ください。", "ご確認ください。"), ("🚲\n見て", "🚲\nご覧ください")]:
            ops = diff_ops(before, after)
            self.assertEqual("".join(x["a"] for x in ops), before)
            self.assertEqual("".join(x["b"] for x in ops), after)


class PublicDemoTests(unittest.TestCase):
    def setUp(self):
        self.provider = ThreadingHTTPServer(("127.0.0.1", 0), Endpoint)
        self.provider.received = []
        self.provider.code = 200
        self.provider.gate = threading.Event()
        self.provider.gate.set()
        self.provider.reply = {"choices": [{"message": {"content": json.dumps(answer(), ensure_ascii=False)}}]}
        self.endpoint_context = serving(self.provider)
        self.endpoint = self.endpoint_context.__enter__()
        self.addCleanup(lambda: self.endpoint_context.__exit__(None, None, None))
        profiles = load_demo_profiles({
            "NVIDIA_API_KEY": "fixture-demo-key",
            "NVIDIA_ENDPOINT": self.endpoint + "/v1",
        })
        self.demo = DemoService(profiles, rate_limit=2)
        self.server = Server(0, demo=self.demo, bind_host="127.0.0.1")
        self.app_context = serving(self.server)
        self.url = self.app_context.__enter__()
        self.addCleanup(lambda: self.app_context.__exit__(None, None, None))

    def test_public_demo_hides_secrets_and_runs_statelessly(self):
        status, health, headers = call(self.url + "/health", headers={"X-Forwarded-Proto": "https"})
        self.assertEqual((status, health), (200, {"ok": True}))
        self.assertIn("noindex", headers.get("X-Robots-Tag", ""))
        self.assertIn("max-age=", headers.get("Strict-Transport-Security", ""))

        status, state, _ = call(self.url + "/api/state")
        self.assertEqual(status, 200)
        raw_state = json.dumps(state)
        self.assertTrue(state["demo"])
        self.assertNotIn("fixture-demo-key", raw_state)
        self.assertNotIn(self.endpoint, raw_state)
        self.assertEqual(state["models"], [{"id": "nvidia", "name": "GLM 5.3 Flash (NVIDIA)"}])

        # Server-side history, preferences, and model mutation routes must be disabled in public demo mode.
        for blocked_path, method, payload in [
            ("/api/history", "GET", None),
            ("/api/preferences", "POST", {"ui": "ja"}),
            ("/api/models", "POST", {"name": "x", "endpoint": self.endpoint}),
            ("/api/models/1", "DELETE", None),
        ]:
            self.assertEqual(call(self.url + blocked_path, method, payload)[0], 404)

        cid = str(uuid.uuid4())
        status, result, _ = call(self.url + "/api/corrections", "POST", {
            "id": cid, "model": "nvidia", "draft": "資料を見てください。\n",
            "subject": "資料", "level": "customer", "explanation": "en",
        })
        self.assertEqual(status, 200)
        self.assertEqual((result["id"], result["corrected"]), (cid, answer()["corrected"]))
        self.assertNotIn("fixture-demo-key", json.dumps(result))
        path, auth, sent = self.provider.received[0]
        self.assertEqual((path, auth, sent["model"], sent["max_tokens"], sent["reasoning_effort"],
                          sent["response_format"]),
                         ("/v1/chat/completions", "Bearer fixture-demo-key", NVIDIA_DEFAULT_MODEL,
                          4096, "low", {"type": "json_object"}))

    def test_public_demo_rate_limit_origin_and_dual_model_priority(self):
        body = {"id": str(uuid.uuid4()), "model": "nvidia", "draft": "見てください",
                "subject": "", "level": "colleague", "explanation": "ja"}
        ip_a = {"X-Forwarded-For": "203.0.113.10"}
        ip_b = {"X-Forwarded-For": "198.51.100.22"}
        self.assertEqual(call(self.url + "/api/corrections", "POST", body, ip_a)[0], 200)
        self.assertEqual(call(self.url + "/api/corrections", "POST", dict(body, id=str(uuid.uuid4())), ip_a)[0], 200)
        self.assertEqual(call(self.url + "/api/corrections", "POST", dict(body, id=str(uuid.uuid4())), ip_a)[:2],
                         (429, {"error": "model_busy"}))
        # A different visitor IP still succeeds.
        self.assertEqual(call(self.url + "/api/corrections", "POST", dict(body, id=str(uuid.uuid4())), ip_b)[0], 200)

        # Cross-origin requests are blocked; HTTPS reverse-proxy Origin matching Host passes.
        self.assertEqual(call(self.url + "/api/state", headers={"Origin": "https://evil.example"})[:2],
                         (403, {"error": "invalid_origin"}))
        self.assertEqual(call(self.url + "/api/state", headers={"Sec-Fetch-Site": "cross-site"})[:2],
                         (403, {"error": "invalid_origin"}))
        proxy_headers = {"Host": "keigo-demo.a.run.app", "X-Forwarded-Proto": "https",
                         "Origin": "https://keigo-demo.a.run.app"}
        self.assertEqual(call(self.url + "/api/state", headers=proxy_headers)[0], 200)

        # Once LLMJP_API_KEY is added alongside NVIDIA_API_KEY, LLM-jp becomes the default active model.
        dual = DemoService(load_demo_profiles({
            "NVIDIA_API_KEY": "fixture-nvidia-key",
            "NVIDIA_ENDPOINT": self.endpoint + "/v1",
            "LLMJP_API_KEY": "fixture-llmjp-key",
            "LLMJP_ENDPOINT": self.endpoint + "/v1",
        })).public_state()
        self.assertEqual(dual["preferences"]["active_model"], "llmjp")
        self.assertEqual([m["id"] for m in dual["models"]], ["llmjp", "nvidia"])
