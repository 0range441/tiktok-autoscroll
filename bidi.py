# -*- coding: utf-8 -*-
"""Минимальный клиент WebDriver BiDi для Firefox (только стандартная библиотека)."""
import base64, json, os, socket, struct, time


class BiDiError(RuntimeError):
    pass


class BiDi:
    def __init__(self, host="127.0.0.1", port=9222, timeout=60):
        self.host, self.port, self.timeout = host, port, timeout
        self.sock = None
        self.buf = b""
        self._id = 0
        self.events = []

    # ---------- websocket ----------
    def connect(self):
        self.sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = ("GET /session HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\n"
               "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n"
               % (self.host, self.port, key))
        self.sock.sendall(req.encode())
        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise BiDiError("handshake closed")
            resp += chunk
        head, self.buf = resp.split(b"\r\n\r\n", 1)
        if b"101" not in head.split(b"\r\n")[0]:
            raise BiDiError("handshake failed: " + head.decode("utf-8", "replace")[:200])

    def _recv_exact(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise BiDiError("connection closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _send(self, obj):
        data = json.dumps(obj).encode()
        mask = os.urandom(4)
        hdr = bytearray([0x81])
        n = len(data)
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr.append(0x80 | 126)
            hdr += struct.pack(">H", n)
        else:
            hdr.append(0x80 | 127)
            hdr += struct.pack(">Q", n)
        hdr += mask
        self.sock.sendall(bytes(hdr) + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _recv_frame(self):
        while True:
            b1, b2 = self._recv_exact(2)
            op = b1 & 0x0F
            ln = b2 & 0x7F
            if ln == 126:
                ln = struct.unpack(">H", self._recv_exact(2))[0]
            elif ln == 127:
                ln = struct.unpack(">Q", self._recv_exact(8))[0]
            payload = self._recv_exact(ln)
            if op == 1:
                return json.loads(payload.decode())
            if op == 8:
                raise BiDiError("websocket closed by peer")
            if op == 9:  # ping -> pong
                continue

    # ---------- commands ----------
    def cmd(self, method, params=None, timeout=None):
        if self.sock is None:
            self.connect()
        self._id += 1
        mid = self._id
        self._send({"id": mid, "method": method, "params": params or {}})
        old = self.sock.gettimeout()
        self.sock.settimeout(timeout or self.timeout)
        try:
            deadline = time.time() + (timeout or self.timeout)
            while True:
                if time.time() > deadline:
                    raise BiDiError("timeout waiting for %s" % method)
                msg = self._recv_frame()
                if msg.get("id") == mid:
                    if msg.get("type") == "error":
                        raise BiDiError("%s -> %s" % (method, json.dumps(msg.get("error"))[:300]))
                    return msg.get("result", {})
                if msg.get("id") is None:
                    self.events.append(msg)
        finally:
            self.sock.settimeout(old)

    def evaluate(self, expression, context=None, await_promise=True, timeout=None):
        res = self.cmd("script.evaluate", {
            "expression": expression,
            "target": {"context": context} if context else {"context": self.context},
            "awaitPromise": await_promise,
            "resultOwnership": "none",
        }, timeout=timeout)
        if res.get("type") == "exception":
            raise BiDiError("JS exception: " + json.dumps(res.get("exceptionDetails"))[:400])
        return unwrap(res.get("result"))

    def navigate(self, url, context=None, timeout=120):
        return self.cmd("browsingContext.navigate",
                        {"url": url, "wait": "complete",
                         "context": context or self.context}, timeout=timeout)

    def screenshot(self, path, context=None):
        res = self.cmd("browsingContext.captureScreenshot", {"context": context or self.context})
        with open(path, "wb") as f:
            f.write(base64.b64decode(res["data"]))

    def new_session(self, capabilities=None):
        res = self.cmd("session.new", {"capabilities": capabilities or {}})
        self.session_id = res.get("sessionId")
        tree = self.cmd("browsingContext.getTree", {})
        ctxs = tree.get("contexts", [])
        # берём контекст с about:home/about:blank или первый вкладки
        self.context = None
        for c in ctxs:
            if c.get("parent") is None:
                self.context = c["context"]
                break
        if self.context is None and ctxs:
            self.context = ctxs[0]["context"]
        return res


def unwrap(value):
    """Распаковать удалённое значение BiDi в питоновский объект."""
    if not isinstance(value, dict):
        return value
    t = value.get("type")
    if t in ("undefined", "null"):
        return None
    if t == "string":
        return value.get("value")
    if t in ("number", "boolean"):
        return value.get("value")
    if t == "array":
        return [unwrap(v) for v in value.get("value", [])]
    if t == "object":
        out = {}
        for pair in value.get("value", []):
            if isinstance(pair, list) and len(pair) == 2:
                k = pair[0]
                k = k.get("value") if isinstance(k, dict) else k
                out[k] = unwrap(pair[1])
        return out
    return value.get("value")
