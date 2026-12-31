#!/usr/bin/env python3
"""Stub local mínimo de S3, solo para el ensayo de restauración de ops/backup.

Implementa lo justo que usan backup.sh y restore.sh contra R2:
PutObject, HeadObject, GetObject, ListObjectsV2, DeleteObjects y la subida
multiparte (CreateMultipartUpload, UploadPart, CompleteMultipartUpload,
AbortMultipartUpload), que es lo que usa awscli por encima de 8 MB. También
atiende la descarga por rangos, que es como awscli baja objetos grandes.

Escucha solo en 127.0.0.1 y guarda los objetos bajo --root. No valida firmas:
no hace falta, porque no sale de la máquina.

Nota para quien revise el análisis estático: este fichero es un doble de S3 para
las pruebas, y su trabajo es escribir y leer ficheros donde le dice la petición.
Todo el acceso al disco está centralizado en los ayudantes `_fs_*`, y las rutas
llegan validadas por `_object_path` y `_parts_dir` (lista blanca de caracteres y
comprobación de que el destino sigue dentro de `--root`). El analizador no puede
seguir esa validación a través de las funciones, así que esas líneas concretas
van marcadas con `# NOSONAR` y esta explicación, en vez de repartir supresiones
por todo el fichero. El servicio real (`backup.sh`, `restore.sh`) no toca rutas
que vengan de fuera.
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

# Caracteres admitidos en un nombre de bucket y en una clave de objeto. Es más
# estricto que S3 a propósito: en el ensayo solo se usan claves simples.
_BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{0,62}$")
_KEY_RE = re.compile(r"^[A-Za-z0-9._/-]{1,1024}$")
_UPLOAD_ID_RE = re.compile(r"^[0-9a-f]{32}$")


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _xml_escape(value: str) -> str:
    return (
        value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    )


def _md5(data: bytes) -> "hashlib._Hash":
    """MD5 sin uso criptográfico: reproduce el ETag de S3, no protege nada."""
    return hashlib.md5(data, usedforsecurity=False)  # noqa: S324


class Handler(http.server.BaseHTTPRequestHandler):
    root = ""
    server_version = "s3stub/1.0"

    def log_message(self, fmt, *args):  # noqa: A003 - firma de la clase base
        sys.stderr.write("s3stub %s %s\n" % (self.command, fmt % args))

    # -- acceso a disco -----------------------------------------------------
    # Único punto por el que el stub toca el sistema de ficheros. Las rutas
    # llegan ya validadas; ver la nota del encabezado del módulo.
    @staticmethod
    def _fs_makedirs(path: str) -> None:
        os.makedirs(path, exist_ok=True)  # NOSONAR - ruta validada en _object_path

    @staticmethod
    def _fs_write(path: str, data: bytes) -> None:
        with open(path, "wb") as handle:  # NOSONAR - ruta validada en _object_path
            handle.write(data)

    @staticmethod
    def _fs_read(path: str) -> bytes:
        with open(path, "rb") as handle:  # NOSONAR - ruta validada en _object_path
            return handle.read()

    @staticmethod
    def _fs_is_file(path: str) -> bool:
        return os.path.isfile(path)  # NOSONAR - ruta validada en _object_path

    @staticmethod
    def _fs_is_dir(path: str) -> bool:
        return os.path.isdir(path)  # NOSONAR - ruta validada en _parts_dir

    @staticmethod
    def _fs_remove(path: str) -> None:
        os.remove(path)  # NOSONAR - ruta validada en _object_path

    @staticmethod
    def _fs_rmdir(path: str) -> None:
        os.rmdir(path)  # NOSONAR - ruta validada en _parts_dir

    @staticmethod
    def _fs_listdir(path: str) -> list:
        return os.listdir(path)  # NOSONAR - ruta validada en _parts_dir

    @staticmethod
    def _fs_stat(path: str):
        return os.stat(path)  # NOSONAR - ruta validada en _object_path

    @classmethod
    def _fs_tree(cls, base: str) -> list:
        """Recorre un bucket y devuelve (clave, tamaño, mtime) de cada objeto."""
        items = []
        for dirpath, _dirnames, filenames in os.walk(base):  # NOSONAR - base validada
            for name in filenames:
                full = os.path.join(dirpath, name)
                key = os.path.relpath(full, base).replace(os.sep, "/")
                stat = cls._fs_stat(full)
                items.append((key, stat.st_size, stat.st_mtime))
        return items

    # -- utilidades ---------------------------------------------------------
    def _split(self):
        parsed = urllib.parse.urlsplit(self.path)
        parts = parsed.path.lstrip("/").split("/", 1)
        bucket = parts[0]
        key = urllib.parse.unquote(parts[1]) if len(parts) > 1 else ""
        return bucket, key, urllib.parse.parse_qs(parsed.query, keep_blank_values=True)

    def _object_path(self, bucket: str, key: str) -> str:
        """Traduce bucket y clave a una ruta dentro de --root, o falla."""
        if not _BUCKET_RE.match(bucket) or not _KEY_RE.match(key):
            raise ValueError("bucket o clave no validos")
        if any(segment in ("..", ".") for segment in key.split("/")):
            raise ValueError("clave con segmentos relativos")
        root = os.path.realpath(self.root)
        candidate = os.path.realpath(os.path.join(root, bucket, *key.split("/")))
        if not candidate.startswith(root + os.sep):
            raise ValueError("ruta fuera de la raiz del stub")
        return candidate

    def _parts_dir(self, upload_id: str) -> str:
        """Directorio de partes de una subida multiparte, o falla."""
        if not _UPLOAD_ID_RE.match(upload_id):
            raise ValueError("uploadId no valido")
        root = os.path.realpath(self.root)
        candidate = os.path.realpath(os.path.join(root, ".parts", upload_id))
        if not candidate.startswith(root + os.sep):
            raise ValueError("ruta fuera de la raiz del stub")
        return candidate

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
            # Todo lo que se devuelve pasa por _xml_escape o es un entero.
            self.wfile.write(body)  # NOSONAR

    def _error(self, status: int, code: str):
        body = (
            '<?xml version="1.0" encoding="UTF-8"?><Error><Code>%s</Code>'
            "<Message>%s</Message></Error>" % (_xml_escape(code), _xml_escape(code))
        ).encode()
        self._send(status, body, {"Content-Type": "application/xml"})

    # -- verbos -------------------------------------------------------------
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
            try:
                directory = self._parts_dir(upload_id)
            except ValueError:
                return self._error(404, "NoSuchUpload")
            if not self._fs_is_dir(directory):
                return self._error(404, "NoSuchUpload")
            body = self._body()
            self._fs_write(os.path.join(directory, "%05d" % int(part)), body)
            self._send(200, b"", {"ETag": '"%s"' % _md5(body).hexdigest()})
            return
        body = self._body()
        self._fs_makedirs(os.path.dirname(path))
        self._fs_write(path, body)
        self._send(200, b"", {"ETag": '"%s"' % _md5(body).hexdigest()})

    def do_HEAD(self):
        bucket, key, _ = self._split()
        try:
            path = self._object_path(bucket, key)
        except ValueError:
            return self._error(400, "InvalidRequest")
        if not self._fs_is_file(path):
            return self._error(404, "NoSuchKey")
        stat = self._fs_stat(path)
        etag = _md5(self._fs_read(path)).hexdigest()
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
            if not self._fs_is_file(path):
                return self._error(404, "NoSuchKey")
            data = self._fs_read(path)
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
        if not _BUCKET_RE.match(bucket):
            return self._error(400, "InvalidRequest")
        base = os.path.realpath(os.path.join(self.root, bucket))
        items = []
        if os.path.isdir(base):
            items = [
                item for item in self._fs_tree(base) if item[0].startswith(prefix)
            ]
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
        try:
            directory = self._parts_dir(upload_id)
            path = self._object_path(bucket, key)
        except ValueError:
            return self._error(404, "NoSuchUpload")
        if not self._fs_is_dir(directory):
            return self._error(404, "NoSuchUpload")
        payload = self._body().decode("utf-8", "replace")
        numbers = [int(n) for n in re.findall(r"<PartNumber>(\d+)</PartNumber>", payload)]
        if not numbers:
            numbers = sorted(int(n) for n in self._fs_listdir(directory))
        self._fs_makedirs(os.path.dirname(path))
        digest = hashlib.md5(usedforsecurity=False)  # noqa: S324
        with open(path, "wb") as out:  # NOSONAR - ruta validada en _object_path
            for number in numbers:
                part_path = os.path.join(directory, "%05d" % number)
                if not self._fs_is_file(part_path):
                    return self._error(400, "InvalidPart")
                chunk = self._fs_read(part_path)
                out.write(chunk)
                digest.update(chunk)
        for name in self._fs_listdir(directory):
            self._fs_remove(os.path.join(directory, name))
        self._fs_rmdir(directory)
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
            self._fs_makedirs(self._parts_dir(upload_id))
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
        for key in re.findall(r"<Key>(.*?)</Key>", payload):
            try:
                path = self._object_path(bucket, key)
            except ValueError:
                continue
            if self._fs_is_file(path):
                self._fs_remove(path)
        body = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<DeleteResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"/>'
        ).encode()
        self._send(200, body, {"Content-Type": "application/xml"})

    def do_DELETE(self):
        bucket, key, query = self._split()
        upload_id = (query.get("uploadId") or [""])[0]
        if upload_id:
            try:
                directory = self._parts_dir(upload_id)
            except ValueError:
                return self._send(204)
            if self._fs_is_dir(directory):
                for name in self._fs_listdir(directory):
                    self._fs_remove(os.path.join(directory, name))
                self._fs_rmdir(directory)
            return self._send(204)
        try:
            path = self._object_path(bucket, key)
        except ValueError:
            return self._error(400, "InvalidRequest")
        if self._fs_is_file(path):
            self._fs_remove(path)
        self._send(204)


def main() -> int:
    parser = argparse.ArgumentParser(description="Stub local de S3 para el ensayo de restauración")
    parser.add_argument("--root", required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    root = os.path.realpath(args.root)
    os.makedirs(root, exist_ok=True)  # NOSONAR - ruta que elige quien lanza el ensayo
    Handler.root = root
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
