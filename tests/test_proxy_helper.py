import socket
import threading
import unittest

from core.proxy_helper import (
    LocalAuthProxyForwarder,
    ensure_chromium_proxy_arg,
    parse_proxy,
    stop_all_proxy_forwarders,
)


class TestProxyHelper(unittest.TestCase):
    def tearDown(self):
        stop_all_proxy_forwarders()

    def test_parse_proxy_formats(self):
        p1 = parse_proxy("1.2.3.4:8080")
        self.assertEqual(
            (p1.scheme, p1.host, p1.port, p1.username, p1.password),
            ("http", "1.2.3.4", 8080, "", ""),
        )
        p2 = parse_proxy("1.2.3.4:8080:user:pass")
        self.assertEqual(
            (p2.scheme, p2.host, p2.port, p2.username, p2.password),
            ("http", "1.2.3.4", 8080, "user", "pass"),
        )
        p3 = parse_proxy("socks5://alice:secret@5.6.7.8:1080")
        self.assertTrue(p3.is_socks5)
        self.assertTrue(p3.has_auth)
        self.assertEqual((p3.host, p3.port, p3.username, p3.password), ("5.6.7.8", 1080, "alice", "secret"))
        self.assertIsNone(parse_proxy("not-a-proxy"))

    def test_local_forwarder_injects_proxy_authorization_header(self):
        received = []
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        upstream_port = srv.getsockname()[1]

        def accept_once():
            conn, _ = srv.accept()
            data = conn.recv(4096)
            received.append(data)
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nOK")
            conn.close()
            srv.close()

        t = threading.Thread(target=accept_once, daemon=True)
        t.start()

        target = parse_proxy(f"http://u1:p1@127.0.0.1:{upstream_port}")
        fwd = LocalAuthProxyForwarder(target)
        local_port = fwd.start()
        try:
            with socket.create_connection(("127.0.0.1", local_port), timeout=3) as cli:
                cli.sendall(b"GET http://example.com/ HTTP/1.1\r\nHost: example.com\r\n\r\n")
                resp = cli.recv(4096)
            self.assertIn(b"200 OK", resp)
            t.join(timeout=2)
            self.assertTrue(received)
            self.assertIn(b"Proxy-Authorization: Basic dTE6cDE=", received[0])
        finally:
            fwd.stop()

    def test_ensure_chromium_proxy_arg_direct_vs_local_forwarder(self):
        self.assertEqual(ensure_chromium_proxy_arg(1, "1.2.3.4:8080"), "http://1.2.3.4:8080")
        arg_auth = ensure_chromium_proxy_arg(2, "http://u:p@1.2.3.4:8080")
        self.assertTrue(arg_auth.startswith("http://127.0.0.1:"))


if __name__ == "__main__":
    unittest.main()
