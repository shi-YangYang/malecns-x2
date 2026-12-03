"""The two screens and the entire browser module graph must work over the public URLs."""
import http.client
import re
import threading
import unittest
from urllib.parse import urljoin

from malecns_backend.api.server import Server
from malecns_lab.exhibit.http import Server as LegacyServer


# Include static imports, side-effect imports, dynamic imports and old module re-exports.
IMPORT = re.compile(r"""(?:\bfrom\s*|\bimport\s*(?:\(\s*)?)["'](\.{1,2}/[^"']+|/static/[^"']+)["']""")


class WebLayout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = Server(0, None, agent_env="/nonexistent/malecns.env")
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def get(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        try:
            conn.request("GET", path)
            response = conn.getresponse()
            return response.status, response.headers.get_content_type(), response.read()
        finally:
            conn.close()

    def test_each_page_loads_the_complete_module_graph(self):
        seen, pending = set(), set()
        for page in ("/", "/control", "/display", "/wall"):
            status, mime, html = self.get(page)
            self.assertEqual((status, mime), (200, "text/html"))
            scripts = re.findall(rb'<script\b[^>]*\bsrc="([^"]+)"', html)
            self.assertTrue(scripts, page)
            pending.update(urljoin(page, src.decode()) for src in scripts)
        while pending:
            path = pending.pop()
            if path in seen:
                continue
            seen.add(path)
            status, mime, body = self.get(path)
            self.assertEqual((status, mime), (200, "text/javascript"), path)
            pending.update(urljoin(path, ref) for ref in IMPORT.findall(body.decode()))
        declared = {"/static/" + key for key in self.server.assets.entries if key.endswith(".js")}
        self.assertEqual(seen, declared)

    def test_compatibility_urls_do_not_expose_private_files(self):
        self.assertIs(LegacyServer, Server)
        for name, target in self.server.assets.aliases.items():
            status, mime, body = self.get("/static/" + name)
            self.assertEqual((status, mime), (200, "text/javascript"), name)
            self.assertEqual(IMPORT.findall(body.decode()), ["/static/" + target], name)
        for path in ("/static/../pyproject.toml", "/static/manifest.json", "/static/api/server.py"):
            self.assertEqual(self.get(path)[0], 404, path)
