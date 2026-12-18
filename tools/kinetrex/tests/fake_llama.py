"""A fake llama-server for the chat tests (no model, no GPU): /v1/chat/completions streams a scripted answer, /props, /slots.
    f = FakeLlama(); f.script([("c", "Hello "), ("c", "world", 0.2)], finish="stop", timings={...}); port = f.port
A script item is (kind, text[, delay_before_seconds]); kind "c" = content, "r" = reasoning_content, "p" = prompt progress (text = (processed, total)),
"t" = a tool call (text = {"name": ..., "arguments": "<json string>"}). f.then(items, finish) queues an answer for the NEXT request (one each, in order; then the
script again): a tool call, then the answer after the tool result.
per_token=True puts the running timings (prompt_n, predicted_n) on every piece, as llama-server does with timings_per_token. f.requests keeps the bodies that were posted.
FakeLlama(chunked=True) talks like the real llama-server: HTTP/1.1, the stream in chunks (one per event), the connection kept; end_delay is the time between the last event
(data: [DONE]) and the chunk that ends the stream (the default server is HTTP/1.0 and ends the stream by closing the connection). KT_FAKE_CHUNKED=1 in the environment makes every fake chunked.
f.slot_calls keeps (action, filename) of every /slots/0?action=... call; with f.slot_dir = a folder the fake keeps slot files like llama-server --slot-save-path does:
save writes <filename>, restore reads it (n_restored 7, or an error when it is not there), erase is ok."""
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer


class FakeLlama:
    def __init__(self, n_ctx=4096, api_key=None, chunked=False, end_delay=0.0):
        chunked = chunked or os.environ.get("KT_FAKE_CHUNKED") == "1"  # KT_FAKE_CHUNKED=1: every fake of a run talks like the real server
        self.n_ctx = n_ctx
        self.chunked, self.end_delay = chunked, end_delay
        self.api_key = api_key  # like llama-server --api-key: everything but /health wants "Authorization: Bearer <key>" (or X-Api-Key), else 401
        self.denied = 0
        self.no_system = False  # a chat template without a system role: a request that has one is refused like llama-server does
        self.max_messages = None  # a request with more messages than this is refused like a conversation that does not fit the context
        self.items, self.finish, self.timings, self.refuse, self.per_token = [("c", "ok")], "stop", None, None, False
        self.requests = []
        self.slot_calls, self.slot_dir = [], None
        self.queue = []  # (items, finish, timings) for the next requests, one each
        self.vision = False  # /props says whether a vision projector is loaded (modalities.vision)
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1" if chunked else "HTTP/1.0"

            def log_message(self, *a):
                pass

            def _emit(self, data):
                """a piece of the stream (a chunk of its own when the server is chunked)"""
                if outer.chunked:
                    data = b"%x\r\n" % len(data) + data + b"\r\n"
                self.wfile.write(data)
                self.wfile.flush()

            def _json(self, code, obj):
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _allowed(self):
                if not outer.api_key or self.path.startswith("/health"):
                    return True
                got = self.headers.get("Authorization", "") or self.headers.get("X-Api-Key", "")
                if got.startswith("Bearer "):
                    got = got[7:]
                if got == outer.api_key:
                    return True
                outer.denied += 1
                self._json(401, {"error": {"code": 401, "message": "Invalid API Key", "type": "authentication_error"}})
                return False

            def do_GET(self):
                if not self._allowed():
                    return
                if self.path.startswith("/health"):
                    self._json(200, {"status": "ok"})
                elif self.path.startswith("/v1/models"):
                    self._json(200, {"data": [{"id": "fake-model.gguf"}]})
                else:
                    self._json(200, {"default_generation_settings": {"n_ctx": outer.n_ctx}, "model_path": "fake-model.gguf", "modalities": {"vision": outer.vision}})

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)) or 0)
                if not self._allowed():
                    return
                if self.path.startswith("/slots"):
                    action = self.path.partition("action=")[2].split("&")[0]
                    try:
                        name = json.loads(body.decode("utf-8") or "{}").get("filename")
                    except ValueError:
                        name = None
                    outer.slot_calls.append((action, name))
                    if outer.slot_dir is not None and name:
                        path = os.path.join(str(outer.slot_dir), name)
                        if action == "save":
                            with open(path, "wb") as f:
                                f.write(b"slot")
                        elif action == "restore" and not os.path.isfile(path):
                            self._json(404, {"error": {"message": "slot file not found"}})
                            return
                    self._json(200, {"n_saved": 1, "n_restored": 7 if outer.slot_dir is not None else 1})
                    return
                try:
                    outer.requests.append(json.loads(body.decode("utf-8")))
                except ValueError:
                    pass
                if outer.refuse:
                    self._json(400, {"error": {"message": outer.refuse}})
                    return
                if outer.no_system and any(m.get("role") == "system" for m in (outer.requests[-1:] or [{}])[0].get("messages", [])):
                    self._json(500, {"error": {"message": "System role not supported"}})
                    return
                if outer.max_messages and len((outer.requests[-1:] or [{}])[0].get("messages", [])) > outer.max_messages:
                    self._json(400, {"error": {"message": "the request exceeds the available context size"}})
                    return
                items, finish, timings = outer.queue.pop(0) if outer.queue else (outer.items, outer.finish, outer.timings)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                if outer.chunked:
                    self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                try:
                    read = made = 0
                    for item in list(items):
                        kind, text = item[0], item[1]
                        if len(item) > 2 and item[2]:
                            time.sleep(item[2])
                        if kind == "p":
                            read = text[0]
                            ev = {"choices": [{"delta": {}}], "prompt_progress": {"total": text[1], "cache": 0, "processed": text[0], "time_ms": 0}}
                        elif kind == "t":
                            ev = {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_fake", "type": "function",
                                                                          "function": {"name": text["name"], "arguments": text["arguments"]}}]}}]}
                        else:
                            made += 1
                            ev = {"choices": [{"delta": {"reasoning_content": text} if kind == "r" else {"content": text}}]}
                            if outer.per_token:
                                ev["timings"] = {"prompt_n": read, "predicted_n": made}
                        self._emit(("data: " + json.dumps(ev) + "\n\n").encode("utf-8"))
                    last = {"choices": [{"delta": {}, "finish_reason": finish}]}
                    if timings is not None:
                        last["timings"] = timings
                    self._emit(("data: " + json.dumps(last) + "\n\ndata: [DONE]\n\n").encode("utf-8"))
                    if outer.chunked:
                        time.sleep(outer.end_delay)
                        self.wfile.write(b"0\r\n\r\n")  # the chunk that ends the stream
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass

        self.srv = (ThreadingHTTPServer if chunked else HTTPServer)(("127.0.0.1", 0), H)  # (a kept connection must not hold up the others)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def script(self, items, finish="stop", timings=None, refuse=None, per_token=False):
        self.items, self.finish, self.timings, self.refuse, self.per_token = items, finish, timings, refuse, per_token
        return self

    def then(self, items, finish="stop", timings=None):
        self.queue.append((items, finish, timings))
        return self

    def close(self):
        self.srv.shutdown()
