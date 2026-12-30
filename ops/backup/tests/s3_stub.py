#!/usr/bin/env python3
"""Stub local mínimo de S3, solo para el ensayo de restauración de ops/backup.

Implementa lo justo que usan backup.sh y restore.sh contra R2:
PutObject, HeadObject, GetObject, ListObjectsV2 y DeleteObjects.
No valida firmas: escucha en 127.0.0.1 y guarda los objetos en --root.
"""

from __future__ import annotations

import argparse
import hashlib
import http.server
import os
import re
import sys
import threading
import urllib.parse
from datetime import datetime, timezone
from email.utils import formatdate


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _xml_escape(value: str) -> str:
    return (
        value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    )


class Handler(http.server.BaseHTTPRequestHandler):
    root = ""
    server_version = "s3stub/1.0"

    def log_message(self, fmt, *args):  # noqa: A003 - firma de la clase base
        sys.stderr.write("s3stub %s %s\n" % (self.command, fmt % args))

    # -- utilidades ---------------------------------------------------------
    def _split(self):
        parsed = urllib.parse.urlsplit(self.path)
        parts = parsed.path.lstrip("/").split("/", 1)
        bucket = parts[0]
        key = urllib.parse.unquote(parts[1]) if len(parts) > 1 else ""
        return bucket, key, urllib.parse.parse_qs(parsed.query, keep_blank_values=True)

    def _object_path(self, bucket: str, key: str) -> str:
        if not bucket or ".." in key.split("/"):
            raise ValueError("ruta no valida")
        return os.path.join(self.root, bucket, *key.split("/"))

    def _body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length else b""

    def _send(self, status: int, body: bytes = b"", headers=None):
        self.send_response(status)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        if not any(name.lower() == "content-length" for name in (headers or {})):
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body and self.command != "HEAD":
            self.wfile.write(body)

    def _error(self, status: int, code: str):
        body = (
            '<?xml version="1.0" encoding="UTF-8"?><Error><Code>%s</Code>'
            "<Message>%s</Message></Error>" % (code, code)
        ).encode()
        self._send(status, body, {"Content-Type": "application/xml"})

    # -- verbos -------------------------------------------------------------
    def do_PUT(self):
        bucket, key, _ = self._split()
        try:
            path = self._object_path(bucket, key)
        except ValueError:
            return self._error(400, "InvalidRequest")
        body = self._body()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(body)
        etag = '"%s"' % hashlib.md5(body).hexdigest()
        self._send(200, b"", {"ETag": etag})

    def do_HEAD(self):
        bucket, key, _ = self._split()
        try:
            path = self._object_path(bucket, key)
        except ValueError:
            return self._error(400, "InvalidRequest")
        if not os.path.isfile(path):
            return self._error(404, "NoSuchKey")
        stat = os.stat(path)
        with open(path, "rb") as handle:
            etag = hashlib.md5(handle.read()).hexdigest()
        self._send(
            200,
            b"",
            {
                "Content-Type": "application/octet-stream",
                "Content-Length": str(stat.st_size),
                "Last-Modified": formatdate(stat.st_mtime, usegmt=True),
                "ETag": '"%s"' % etag,
            },
        )

    def do_GET(self):
        bucket, key, query = self._split()
        if key:
            try:
                path = self._object_path(bucket, key)
            except ValueError:
                return self._error(400, "InvalidRequest")
            if not os.path.isfile(path):
                return self._error(404, "NoSuchKey")
            with open(path, "rb") as handle:
                self._send(200, handle.read(), {"Content-Type": "application/octet-stream"})
            return
        if "location" in query:
            body = (
                '<?xml version="1.0" encoding="UTF-8"?><LocationConstraint '
                'xmlns="http://s3.amazonaws.com/doc/2006-03-01/">auto</LocationConstraint>'
            ).encode()
            return self._send(200, body, {"Content-Type": "application/xml"})
        return self._list(bucket, query)

    def _list(self, bucket: str, query):
        prefix = (query.get("prefix") or [""])[0]
        base = os.path.join(self.root, bucket)
        items = []
        for dirpath, _dirnames, filenames in os.walk(base):
            for name in filenames:
                full = os.path.join(dirpath, name)
                key = os.path.relpath(full, base).replace(os.sep, "/")
                if not key.startswith(prefix):
                    continue
                stat = os.stat(full)
                items.append((key, stat.st_size, stat.st_mtime))
        items.sort(key=lambda item: item[0])
        parts = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">',
            "<Name>%s</Name><Prefix>%s</Prefix><KeyCount>%d</KeyCount>"
            "<MaxKeys>1000</MaxKeys><IsTruncated>false</IsTruncated>"
            % (_xml_escape(bucket), _xml_escape(prefix), len(items)),
        ]
        for key, size, mtime in items:
            parts.append(
                "<Contents><Key>%s</Key><LastModified>%s</LastModified>"
                '<ETag>"x"</ETag><Size>%d</Size><StorageClass>STANDARD</StorageClass></Contents>'
                % (_xml_escape(key), _iso(mtime), size)
            )
        parts.append("</ListBucketResult>")
        body = "".join(parts).encode()
        self._send(200, body, {"Content-Type": "application/xml"})

    def do_POST(self):
        bucket, _key, query = self._split()
        if "delete" not in query:
            return self._error(400, "InvalidRequest")
        payload = self._body().decode("utf-8", "replace")
        keys = re.findall(r"<Key>(.*?)</Key>", payload)
        for key in keys:
            try:
                path = self._object_path(bucket, key)
            except ValueError:
                continue
            if os.path.isfile(path):
                os.remove(path)
        body = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<DeleteResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"/>'
        ).encode()
        self._send(200, body, {"Content-Type": "application/xml"})

    def do_DELETE(self):
        bucket, key, _ = self._split()
        try:
            path = self._object_path(bucket, key)
        except ValueError:
            return self._error(400, "InvalidRequest")
        if os.path.isfile(path):
            os.remove(path)
        self._send(204)


def main() -> int:
    parser = argparse.ArgumentParser(description="Stub local de S3 para el ensayo de restauración")
    parser.add_argument("--root", required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    os.makedirs(args.root, exist_ok=True)
    Handler.root = os.path.abspath(args.root)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    sys.stderr.write("s3stub listening on 127.0.0.1:%d root=%s\n" % (args.port, Handler.root))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        thread.join()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
