import argparse
import json
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit


def database_path(snapshot_path):
    return snapshot_path.with_name(snapshot_path.name + '.sqlite3')


class Store:
    def __init__(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.db = sqlite3.connect(database_path(path), check_same_thread=False)
        try:
            mode = self.db.execute('PRAGMA journal_mode=WAL').fetchone()[0]
            if mode != 'wal':
                raise ValueError('Could not enable SQLite WAL mode')
            self.db.execute('PRAGMA synchronous=FULL')
            self.initialize(path)
        except Exception:
            self.db.close()
            raise

    def initialize(self, path):
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            exists = self.db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='kv'"
            ).fetchone()
            if exists:
                return
            data = json.loads(path.read_text('utf-8')) if path.exists() else {}
            if not isinstance(data, dict) or not all(isinstance(value, str) for value in data.values()):
                raise ValueError('Snapshot must be a JSON object mapping strings to strings')
            self.db.execute('CREATE TABLE kv (key TEXT PRIMARY KEY, value BLOB NOT NULL) WITHOUT ROWID')
            self.db.executemany('INSERT INTO kv VALUES (?, ?)', ((key, value.encode('utf-8', 'surrogatepass')) for key, value in data.items()))

    def execute(self, method, key, value=None):
        with self.lock, self.db:
            if method == 'GET':
                row = self.db.execute('SELECT value FROM kv WHERE key = ?', (key,)).fetchone()
                if row is not None:
                    return 200, {'key': key, 'value': row[0].decode('utf-8', 'surrogatepass')}
            elif method == 'PUT':
                self.db.execute(
                    'INSERT INTO kv VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value',
                    (key, value.encode('utf-8', 'surrogatepass')),
                )
                return 200, {'key': key, 'value': value}
            elif self.db.execute('DELETE FROM kv WHERE key = ?', (key,)).rowcount:
                return 200, {'key': key, 'deleted': True}
            return 404, {'error': 'Key not found'}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    wbufsize = 8192
    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def log_message(self, *_):
        pass  # Structured application log below replaces default access logging.

    def process(self):
        key = None
        operation = 'DEL' if self.command == 'DELETE' else self.command
        status, payload = 500, {'error': 'Internal server error'}
        body_pending = (
            self.command == 'PUT'
            or self.headers.get('Content-Length', '0') != '0'
            or 'Transfer-Encoding' in self.headers
        )
        try:
            path = urlsplit(self.path).path
            if not path.startswith('/kv/') or not path[4:]:
                status, payload = 400, {'error': 'Use /kv/<nonempty-key>'}
            else:
                key = unquote(path[4:], errors='strict')
                if len(key.encode('utf-8')) > 1024:
                    raise ValueError('Key exceeds 1024 bytes')
                value = None
                if self.command == 'PUT':
                    if self.headers.get('Transfer-Encoding'):
                        raise ValueError('Transfer-Encoding is unsupported; use Content-Length')
                    length = int(self.headers.get('Content-Length', '-1'))
                    if not 0 <= length <= 1048576:
                        raise ValueError('Content-Length must be between 0 and 1048576')
                    raw = self.rfile.read(length)
                    if len(raw) != length:
                        raise ValueError('Incomplete request body')
                    body_pending = False
                    body = json.loads(raw)
                    if not isinstance(body, dict) or not isinstance(body.get('value'), str):
                        raise ValueError('PUT requires JSON: {"value": "a string"}')
                    value = body['value']
                status, payload = self.server.store.execute(operation, key, value)
        except (ValueError, UnicodeError) as exc:
            status, payload = 400, {'error': str(exc)}
        except (TimeoutError, ConnectionError):
            status, payload = 408, {'error': 'Request timed out or disconnected'}
        except (OSError, sqlite3.Error):
            logging.exception('Storage or socket failure')
            status, payload = 500, {'error': 'Storage unavailable; operation not acknowledged'}
        finally:
            logging.info(json.dumps({'operation': operation, 'key': key, 'status': status}, ensure_ascii=True))
        encoded = json.dumps(payload, ensure_ascii=True).encode()
        try:
            if status != 200:
                self.close_connection = True

            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(encoded)))

            if self.close_connection:
                self.send_header('Connection', 'close')

            self.end_headers()
            self.wfile.write(encoded)
        except (OSError, TimeoutError):
            self.close_connection = True

    do_GET = process
    do_PUT = process
    do_DELETE = process
    do_DEL = process  # Also accept the assignment's literal DEL method.


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default='0.0.0.0')
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--data', default='data/store.json')
    parser.add_argument('--log', default='logs/operations.log')
    args = parser.parse_args()
    Path(args.log).parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(args.log, maxBytes=5_000_000, backupCount=3)
    formatter = logging.Formatter('%(asctime)sZ %(levelname)s %(message)s', '%Y-%m-%dT%H:%M:%S')
    formatter.converter = time.gmtime
    handler.setFormatter(formatter)
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    try:
        store = Store(args.data)
        try:
            with ThreadingHTTPServer((args.host, args.port), Handler) as server:
                server.store = store
                print(f'Listening on http://{args.host}:{args.port}; Ctrl+C to stop', flush=True)
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass
        finally:
            with store.lock:
                store.db.close()
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f'Cannot start server: {exc}\n')


if __name__ == '__main__':
    main()
