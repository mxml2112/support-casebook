"""The client side of the case: the isolation tests and the working sync."""
from __future__ import annotations

import argparse
import gzip
import http.client
import json
from datetime import date, timedelta
from typing import Iterator
from urllib.parse import urlencode

from api import running

YEAR = (date(2025, 1, 1), date(2025, 12, 31))
QUARTER = (date(2025, 1, 1), date(2025, 3, 31))
MONTH = (date(2025, 1, 1), date(2025, 1, 31))


class ApiError(Exception):
    """A response other than 200."""

    def __init__(self, status: int, request_id: str | None) -> None:
        super().__init__(f'HTTP {status} ({request_id})')
        self.status = status


def get(port: int, window: tuple[date, date], gzip_header: bool, page: int | None = None,
        page_size: int | None = None) -> dict:
    """Request one window of the catalogue."""
    params = {'updated_from': window[0].isoformat(), 'updated_to': window[1].isoformat()}
    if page_size:
        params |= {'page': str(page or 1), 'page_size': str(page_size)}
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
    try:
        # skip_accept_encoding: http.client would otherwise add "Accept-Encoding: identity" by itself.
        connection.putrequest('GET', f'/v1/books?{urlencode(params)}', skip_accept_encoding=True)
        if gzip_header:
            connection.putheader('Accept-Encoding', 'gzip')
        connection.endheaders()
        response = connection.getresponse()
        body = response.read()
    finally:
        connection.close()
    if response.status != 200:
        raise ApiError(response.status, response.getheader('X-Request-Id'))
    if response.getheader('Content-Encoding') == 'gzip':
        body = gzip.decompress(body)
    return json.loads(body)


def windows(start: date, end: date, days: int) -> Iterator[tuple[date, date]]:
    """Split a period into nonoverlapping windows; days must be positive."""
    if days <= 0:
        raise ValueError('days must be positive')
    while start <= end:
        last = min(start + timedelta(days=days - 1), end)
        yield start, last
        start = last + timedelta(days=1)


def sync(port: int, days: int = 31, page_size: int = 100) -> list[dict]:
    """Read the whole year with the header, small windows and pages."""
    books: list[dict] = []
    for window in windows(*YEAR, days):
        page: int | None = 1
        while page:
            answer = get(port, window, True, page, page_size)
            books += answer['items']
            page = answer['next_page']
    return books


def status(port: int, *args, **kwargs) -> int:
    """Return only the HTTP status of a request."""
    try:
        get(port, *args, **kwargs)
    except ApiError as exc:
        return exc.status
    return 200


def matrix(port: int) -> list[tuple[str, str, int, int]]:
    """Change one thing at a time: header, window and pagination."""
    rows = []
    for name, window in (('1 month', MONTH), ('1 quarter', QUARTER), ('1 year', YEAR)):
        for label, size in (('no', None), ('100 per page', 100)):
            rows.append((name, label, status(port, window, False, page_size=size),
                         status(port, window, True, page_size=size)))
    return rows


def main() -> None:
    """Run one of the demonstrations against a local copy of the API."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['matrix', 'sync', 'log'])
    command = parser.parse_args().command
    with running() as server:
        if command == 'sync':
            books = sync(server.server_port)
            print(f'{len(books)} records, {len({b["id"] for b in books})} unique, {len(server.log)} requests')
            return
        rows = matrix(server.server_port)
        if command == 'log':
            print('\n'.join(json.dumps(entry) for entry in server.log))
            return
        print('| Window | Pagination | Without gzip header | With gzip header |\n| --- | --- | --- | --- |')
        for row in rows:
            print('| ' + ' | '.join(map(str, row)) + ' |')


if __name__ == '__main__':
    main()
