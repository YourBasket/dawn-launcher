"""A tiny stand-in for the Google Drive API, backed by a dict."""
import hashlib
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

FOLDER = "application/vnd.google-apps.folder"


class FakeDrive:
    def __init__(self):
        self.items, self.downloads, self.page_size, self.count = {}, [], 2, 0
        self.root = self.add("Main folder")
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def send(self, code, body):
                body = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                url = urlparse(self.path)
                q = {k: v[0] for k, v in parse_qs(url.query).items()}
                if self.headers.get("X-Goog-Api-Key") != "good-key":
                    return self.send(400, {"error": {"message": "API key not valid."}})
                if url.path == "/files":
                    parent = re.match(r"'(.+)' in parents", q["q"]).group(1)
                    kids = [fake.public(i) for i, v in fake.items.items() if v["parent"] == parent]
                    start = int(q.get("pageToken", 0))
                    page = {"files": kids[start:start + fake.page_size]}
                    if start + fake.page_size < len(kids):
                        page["nextPageToken"] = str(start + fake.page_size)
                    return self.send(200, page)
                item = url.path.rsplit("/", 1)[1]
                if item not in fake.items:
                    return self.send(404, {"error": {"message": "File not found"}})
                if q.get("alt") == "media":
                    fake.downloads.append(fake.items[item]["name"])
                    return self.send(200, fake.items[item]["data"])
                self.send(200, fake.public(item))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def add(self, name, parent=None, data=None, mime=None):
        self.count += 1
        item = f"item-{self.count:08d}"
        self.items[item] = {"name": name, "parent": parent, "data": data, "n": self.count,
                            "mime": mime or (FOLDER if data is None else "application/octet-stream")}
        return item

    def public(self, item):
        v = self.items[item]
        out = {"id": item, "name": v["name"], "mimeType": v["mime"], "modifiedTime": f"{v['n']:08d}"}
        if v["data"] is not None:
            out |= {"md5Checksum": hashlib.md5(v["data"]).hexdigest(), "size": str(len(v["data"]))}
        return out
