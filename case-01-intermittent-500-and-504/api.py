"""A fictional book catalogue API with two deliberate defects.

1. The response serializer only knows gzip. A request that does not accept gzip gets HTTP 500.
2. A gateway in front of the API gives up after GATEWAY_LIMIT_MS. Expensive queries get HTTP 504.

Query cost is calculated, not measured: no request really takes seconds, so every run is the same.
"""
from __future__ import annotations

import argparse
import gzip
import json
import threading
from contextlib import contextmanager
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Iterator
from urllib.parse import parse_qs, urlsplit

GATEWAY_LIMIT_MS = 5000
BASE_MS = 40
SCAN_MS_PER_ROW = 2
RETURN_MS_PER_ROW = 10
MAX_PAGE_SIZE = 500

BOOKS = sorted(
    ({'id': f'BK-{i:04}', 'title': f'Sample Book {i:04}',
      'updated_at': (date(2025, 1, 1) + timedelta(days=i % 365)).isoformat()} for i in range(2400)),
    key=lambda book: (book['updated_at'], book['id']))


class EncoderNotFound(Exception):
    """The serializer has no encoder for what the client accepts."""


def accepts_gzip(header: str | None) -> bool:
    """Say whether an Accept-Encoding header allows gzip. An explicit gzip entry wins over "*"."""
    allowed: dict[str, bool] = {}
    for part in (header or '').split(','):
        name, _, params = part.partition(';')
        name = name.strip().lower()
        if name in ('gzip', '*'):
            # setdefault: if a coding is listed twice, the first entry still decides, as before.
            allowed.setdefault(name, params.replace(' ', '').lower() not in ('q=0', 'q=0.0', 'q=0.00', 'q=0.000'))
    return allowed.get('gzip', allowed.get('*', False))


def serialize(payload: Any, accept_encoding: str | None) -> bytes:
    """Encode a payload. Defect 1: there is no fallback to an uncompressed body."""
    if not accepts_gzip(accept_encoding):
        raise EncoderNotFound(f'no encoder for Accept-Encoding: {accept_encoding}')
    return gzip.compress(json.dumps(payload).encode('utf-8'), mtime=0)


def query(params: dict[str, str]) -> tuple[dict, int]:
    """Return the payload and its calculated cost in milliseconds."""
    start = date.fromisoformat(params['updated_from']).isoformat()
    end = date.fromisoformat(params['updated_to']).isoformat()
    if start > end:
        raise ValueError('updated_from is after updated_to')
    matches = [book for book in BOOKS if start <= book['updated_at'] <= end]
    items, next_page = matches, None
    if 'page_size' in params:
        size, page = int(params['page_size']), int(params.get('page', 1))
        if not 1 <= size <= MAX_PAGE_SIZE or page < 1:
            raise ValueError('page or page_size out of range')
        items = matches[(page - 1) * size:page * size]
        next_page = page + 1 if page * size < len(matches) else None
    cost = BASE_MS + SCAN_MS_PER_ROW * len(matches) + RETURN_MS_PER_ROW * len(items)
    return {'total': len(matches), 'next_page': next_page, 'items': items}, cost


class Server(ThreadingHTTPServer):
    """HTTP server that keeps its access log in memory."""

    def __init__(self, port: int = 0, echo: bool = False) -> None:
        super().__init__(('127.0.0.1', port), Handler)
        self.log: list[dict] = []
        self.echo = echo
        self.lock = threading.Lock()

    def record(self, entry: dict) -> str:
        """Add a log entry and return its request ID."""
        with self.lock:
            entry = {'request_id': f'req-{len(self.log) + 1:04}', **entry}
            self.log.append(entry)
        if self.echo:
            print(json.dumps(entry), flush=True)
        return entry['request_id']


class Handler(BaseHTTPRequestHandler):
    """Gateway and API in one handler."""

    server: Server

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        accept = self.headers.get('Accept-Encoding')
        entry: dict[str, Any] = {'path': self.path, 'accept_encoding': accept}
        if url.path != '/v1/books':
            return self.fail(404, 'not_found', entry)
        try:
            payload, cost = query({key: values[0] for key, values in parse_qs(url.query).items()})
        except (KeyError, ValueError):
            return self.fail(400, 'invalid_query', entry)
        entry['upstream_ms'] = cost
        if cost > GATEWAY_LIMIT_MS:
            return self.fail(504, 'gateway_timeout', entry)
        try:
            body = serialize(payload, accept)
        except EncoderNotFound as exc:
            return self.fail(500, 'internal_error', {**entry, 'exception': f'EncoderNotFound: {exc}'})
        self.reply(200, body, self.server.record({**entry, 'status': 200}), 'gzip')

    def fail(self, status: int, code: str, entry: dict) -> None:
        """Log an error and send the little that a client gets to see."""
        request_id = self.server.record({**entry, 'status': status})
        self.reply(status, json.dumps({'error': code, 'request_id': request_id}).encode('utf-8'), request_id)

    def reply(self, status: int, body: bytes, request_id: str, encoding: str | None = None) -> None:
        """Send a JSON response."""
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('X-Request-Id', request_id)
        if encoding:
            self.send_header('Content-Encoding', encoding)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        """Silence the default log; Server.record replaces it."""


@contextmanager
def running() -> Iterator[Server]:
    """Run the API on a free local port."""
    server = Server()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Run the fictional API locally.')
    parser.add_argument('--port', type=int, default=8080)
    api = Server(parser.parse_args().port, echo=True)
    print(f'http://127.0.0.1:{api.server_port}/v1/books (Ctrl+C to stop)', flush=True)
    try:
        api.serve_forever()
    except KeyboardInterrupt:
        api.server_close()
