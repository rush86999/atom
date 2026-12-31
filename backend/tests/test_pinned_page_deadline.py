import socket
import threading
import time
import pytest
import core.asset_content_receipt as acr

HOST, IP = "cdn.shopify.com", "203.0.113.10"
URL = "https://cdn.shopify.com/trickle.png"


def _connect_to(monkeypatch, client):
    def connect(self):
        self.sock = client
        self.sock.settimeout(self.timeout)
    monkeypatch.setattr(acr._PinnedHTTPSConnection, "connect", connect)


def _read_request(sock):
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf += chunk
    return buf


@pytest.mark.parametrize("prefix", [
    b"HTTP/1.1 200 OK\r\nContent-Type: image/png\r\nConnection: close\r\n\r\n",
    b"HTTP/1.1 200 OK\r\nContent-Type: image/png\r\nX-Trickle: "],
    ids=["partial-body", "partial-headers"])
def test_absolute_deadline_interrupts_trickle(monkeypatch, prefix):
    server, client = socket.socketpair(); stop = threading.Event()
    errors, results = [], []

    def serve():
        try:
            if not _read_request(server):
                return
            server.sendall(prefix)
            for _ in range(60):  # 3s of trickle, far beyond the 0.2s deadline
                if stop.wait(0.05):
                    return
                server.sendall(b"x")
        except OSError:
            pass

    _connect_to(monkeypatch, client)
    st = threading.Thread(target=serve, daemon=True)
    st.start()
    started = time.monotonic()

    def work():
        try:
            results.append(acr._http_get_pinned(
                URL, HOST, IP, timeout=2.0, deadline=started + 0.2, max_bytes=1024))
        except Exception as exc:
            errors.append(exc)

    wt = threading.Thread(target=work, daemon=True)
    wt.start()
    wt.join(1.0)
    elapsed = time.monotonic() - started
    try:
        assert not wt.is_alive() and 0.1 <= elapsed < 1.0, "not an absolute-deadline failure"
        assert errors and not results, "deadline must raise, not return partial data"
        assert isinstance(errors[0], TimeoutError)
        stop.set()
        st.join(1.0)
        assert not st.is_alive()
        server.settimeout(0.5)
        try:
            closed = server.recv(1) == b""
        except (ConnectionResetError, BrokenPipeError):
            closed = True
        assert closed, "worker did not close its connection"
    finally:
        stop.set()
        for sock in (server, client):
            sock.close()
        st.join(1.0)
        wt.join(1.0)


def test_success_wire_utf8_encoding_preserves_url(monkeypatch):
    server, client = socket.socketpair()
    url = "https://cdn.shopify.com/画像%20テスト;w=300;h=200?q=hello%20world&v=1;2"
    target = "/%E7%94%BB%E5%83%8F%20%E3%83%86%E3%82%B9%E3%83%88;w=300;h=200?q=hello%20world&v=1;2"
    seen = []

    def serve():
        try:
            seen.append(_read_request(server))
            server.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: image/png\r\n"
                           b"Content-Length: 5\r\nConnection: close\r\n\r\nhello")
        except OSError:
            pass

    _connect_to(monkeypatch, client)
    st = threading.Thread(target=serve, daemon=True)
    st.start()
    try:
        resp = acr._http_get_pinned(
            url, HOST, IP, timeout=2.0, deadline=time.monotonic() + 2, max_bytes=1024)
        st.join(1.0)
        assert seen and seen[0].split(b"\r\n", 1)[0].decode("ascii") == f"GET {target} HTTP/1.1"
        assert resp.status == 200 and resp.body == b"hello"
        assert resp.url == url
    finally:
        for sock in (server, client):
            sock.close()
        st.join(1.0)
