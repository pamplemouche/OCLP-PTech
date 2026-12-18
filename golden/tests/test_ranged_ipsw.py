import http.server, io, os, sys, tempfile, threading, unittest, zipfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import ranged_ipsw  # noqa: E402

MEMBER = bytes(range(256)) * 2048  # 512 Kio, membre stocké
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
    z.writestr("OS.dmg", MEMBER)
BLOB = buf.getvalue()

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Length", str(len(BLOB)))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
    def do_GET(self):
        start, end = (int(x) for x in
                      self.headers["Range"].removeprefix("bytes=").split("-"))
        body = BLOB[start:end + 1]
        self.send_response(206)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

class TestResumableMember(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        cls.url = f"http://127.0.0.1:{cls.server.server_port}/x.ipsw"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        # rows synthétiques: offset local header = 0 dans notre zip
        cls.rows = {"OS.dmg": (0, len(MEMBER), len(MEMBER), 0)}

    def test_download_pause_cache(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "OS.dmg")
            cancel = threading.Event(); cancel.set()
            with self.assertRaises(InterruptedError):
                ranged_ipsw.fetch_member_resumable(
                    self.url, self.rows, "OS.dmg", out,
                    cancel=cancel, log=lambda *a: None)
            calls = []
            ranged_ipsw.fetch_member_resumable(
                self.url, self.rows, "OS.dmg", out, connections=2,
                progress=lambda a, b: calls.append((a, b)),
                log=lambda *a: None)
            with open(out, "rb") as f:
                self.assertEqual(f.read(), MEMBER)
            self.assertEqual(calls[-1], (len(MEMBER), len(MEMBER)))
            # cache vérifié sauté, même serveur mort
            ranged_ipsw.fetch_member_resumable(
                "http://127.0.0.1:1/x", self.rows, "OS.dmg", out,
                log=lambda *a: None)

if __name__ == "__main__":
    unittest.main()
