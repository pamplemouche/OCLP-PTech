import hashlib
import http.server
import os
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import fast_fetch  # noqa: E402

DATA = bytes(range(256)) * 4096  # 1 Mio


class RangeHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Length", str(len(DATA)))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()

    def do_GET(self):
        rng = self.headers.get("Range", "")
        start, end = (int(x) for x in rng.removeprefix("bytes=").split("-"))
        body = DATA[start:end + 1]
        self.send_response(206)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class TestFastFetch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.HTTPServer(("127.0.0.1", 0), RangeHandler)
        cls.url = f"http://127.0.0.1:{cls.server.server_port}/f.bin"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.sha = hashlib.sha256(DATA).hexdigest()

    def test_parallel_download_and_cache(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "f.bin")
            fast_fetch.download(self.url, path, size=len(DATA),
                                sha256=self.sha, connections=4,
                                chunk=65536, log=lambda *a: None)
            with open(path, "rb") as f:
                self.assertEqual(f.read(), DATA)
            self.assertTrue(fast_fetch.cached_ok(path, len(DATA), self.sha))

    def test_resume_skips_done_chunks(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "f.bin")
            part = path + ".part"
            with open(part, "wb") as f:
                f.truncate(len(DATA))
                f.write(DATA[:65536])
            import json
            with open(path + ".part.json", "w") as f:
                json.dump({"size": len(DATA), "done": [0]}, f)
            fast_fetch.download(self.url, path, size=len(DATA),
                                sha256=self.sha, connections=4,
                                chunk=65536, log=lambda *a: None)
            with open(path, "rb") as f:
                self.assertEqual(f.read(), DATA)

    def test_bad_hash_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "f.bin")
            with self.assertRaises(IOError):
                fast_fetch.download(self.url, path, size=len(DATA),
                                    sha256="0" * 64, connections=2,
                                    chunk=65536, log=lambda *a: None)

    def test_eta(self):
        # 37,7 Go à 20 Mo/s ≈ 31 min
        self.assertAlmostEqual(fast_fetch.eta_minutes(37_700_000_000),
                               31.4, delta=0.2)


if __name__ == "__main__":
    unittest.main()


class TestProgressCancelMarker(unittest.TestCase):
    def test_progress_cancel_and_verified_marker(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "f.bin")
            calls = []
            fast_fetch.download(TestFastFetch.url, path, size=len(DATA),
                                sha256=TestFastFetch.sha, connections=2,
                                chunk=65536, log=lambda *a: None,
                                progress=lambda a, b: calls.append((a, b)))
            self.assertEqual(calls[-1], (len(DATA), len(DATA)))
            self.assertTrue(os.path.exists(path + ".verified.json"))
            # cache vérifié: sauté même si le serveur disparaissait
            fast_fetch.download("http://127.0.0.1:1/x", path,
                                size=len(DATA), sha256=TestFastFetch.sha,
                                log=lambda *a: None)
            cancel = threading.Event()
            cancel.set()
            with self.assertRaises(InterruptedError):
                fast_fetch.download(TestFastFetch.url,
                                    os.path.join(d, "g.bin"),
                                    size=len(DATA), connections=1,
                                    chunk=65536, log=lambda *a: None,
                                    cancel=cancel)
