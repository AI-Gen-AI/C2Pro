#!/usr/bin/env python3
"""Stub local mínimo de S3, solo para el ensayo de restauración de ops/backup.

Implementa lo justo que usan backup.sh y restore.sh contra R2:
PutObject, HeadObject, GetObject, ListObjectsV2, DeleteObjects y la subida
multiparte (CreateMultipartUpload, UploadPart, CompleteMultipartUpload,
AbortMultipartUpload), que es lo que usa awscli por encima de 8 MB.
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
import uuid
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
    def _parts_dir(self, upload_id: str) -> str:
        return os.path.join(self.root, ".parts", upload_id)

    def do_PUT(self):
        bucket, key, query = self._split()
        try:
            path = self._object_path(bucket, key)
        except ValueError:
            return self._error(400, "InvalidRequest")
        upload_id = (query.get("uploadId") or [""])[0]
        if upload_id:
            part = (query.get("partNumber") or [""])[0]
            if not part.isdigit():
                return self._error(400, "InvalidPart")
            directory = self._parts_dir(upload_id)
            if not os.path.isdir(directory):
                return self._error(404, "NoSuchUpload")
            body = self._body()
            with open(os.path.join(directory, "%05d" % int(part)), "wb") as handle:
                handle.write(body)
            self._send(200, b"", {"ETag": '"%s"' % hashlib.md5(body).hexdigest()})
            return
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
                data = handle.read()
            # awscli descarga por rangos en paralelo por encima de 8 MB.
            header = self.headers.get("Range") or ""
            match = re.match(r"bytes=(\d*)-(\d*)", header)
            if match:
                start_s, end_s = match.groups()
                total = len(data)
                start = int(start_s) if start_s else 0
                end = int(end_s) if end_s else total - 1
                end = min(end, total - 1)
                if start > end or start >= total:
                    return self._error(416, "InvalidRange")
                chunk = data[start:end + 1]
                self._send(
                    206,
                    chunk,
                    {
                        "Content-Type": "application/octet-stream",
                        "Content-Range": "bytes %d-%d/%d" % (start, end, total),
                    },
                )
                return
            self._send(200, data, {"Content-Type": "application/octet-stream"})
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

    def _complete_multipart(self, bucket: str, key: str, upload_id: str):
        directory = self._parts_dir(upload_id)
        if not os.path.isdir(directory):
            return self._error(404, "NoSuchUpload")
        payload = self._body().decode("utf-8", "replace")
        numbers = [int(n) for n in re.findall(r"<PartNumber>(\d+)</PartNumber>", payload)]
        if not numbers:
            numbers = sorted(int(n) for n in os.listdir(directory))
        path = self._object_path(bucket, key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        digest = hashlib.md5()
        with open(path, "wb") as out:
            for number in numbers:
                part_path = os.path.join(directory, "%05d" % number)
                if not os.path.isfile(part_path):
                    return self._error(400, "InvalidPart")
                with open(part_path, "rb") as handle:
                    chunk = handle.read()
                out.write(chunk)
                digest.update(chunk)
        for name in os.listdir(directory):
            os.remove(os.path.join(directory, name))
        os.rmdir(directory)
        body = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<CompleteMultipartUploadResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
            "<Bucket>%s</Bucket><Key>%s</Key><ETag>\"%s\"</ETag></CompleteMultipartUploadResult>"
            % (_xml_escape(bucket), _xml_escape(key), digest.hexdigest())
        ).encode()
        self._send(200, body, {"Content-Type": "application/xml"})

    def do_POST(self):
        bucket, key, query = self._split()
        if key and "uploads" in query:
            upload_id = uuid.uuid4().hex
            os.makedirs(self._parts_dir(upload_id), exist_ok=True)
            body = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<InitiateMultipartUploadResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                "<Bucket>%s</Bucket><Key>%s</Key><UploadId>%s</UploadId>"
                "</InitiateMultipartUploadResult>"
                % (_xml_escape(bucket), _xml_escape(key), upload_id)
            ).encode()
            return self._send(200, body, {"Content-Type": "application/xml"})
        if key and "uploadId" in query:
            return self._complete_multipart(bucket, key, (query.get("uploadId") or [""])[0])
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
        bucket, key, query = self._split()
        upload_id = (query.get("uploadId") or [""])[0]
        if upload_id:
            directory = self._parts_dir(upload_id)
            if os.path.isdir(directory):
                for name in os.listdir(directory):
                    os.remove(os.path.join(directory, name))
                os.rmdir(directory)
            return self._send(204)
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
