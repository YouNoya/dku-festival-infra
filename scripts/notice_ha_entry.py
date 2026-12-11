"""Read-only loopback entry point for two independent lab SSH paths."""
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re
from urllib.parse import urlsplit


PATH = re.compile(r"/(?:festival(?:/assets/[a-z.]+)?|notices(?:/[0-9]+)?|health/(?:live|ready)|version)")
MAX_RESPONSE = 1024 * 1024


def read_at(port, path):
    connection = HTTPConnection("127.0.0.1", port, timeout=0.9)
    try:
        connection.request("GET", path, headers={"Connection": "close"})
        with connection.getresponse() as response:
            body = response.read(MAX_RESPONSE + 1)
            if len(body) > MAX_RESPONSE:
                return None
            headers = {name: response.getheader(name) for name in (
                "Content-Type", "Content-Security-Policy", "X-Request-ID",
            )}
            return response.status, headers, body
    except (OSError, HTTPException):
        return None
    finally:
        connection.close()


def entry_point(port, paths):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            self.send_error(405)

        def do_GET(self):
            try:
                uri = urlsplit(self.path)
            except ValueError:
                self.send_error(400)
                return
            if uri.scheme or uri.netloc or not PATH.fullmatch(uri.path):
                self.send_error(404)
                return
            for label, upstream in zip(("a", "b"), paths, strict=True):
                health = read_at(upstream, "/health/ready")
                if not health or health[0] != 200:
                    continue
                result = read_at(upstream, self.path)
                if not result or result[0] >= 500:
                    continue
                status, headers, body = result
                self.send_response(status)
                self.send_header("X-Notice-HA-Route", label)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                for name, value in headers.items():
                    if value:
                        self.send_header(name, value)
                self.end_headers()
                try:
                    self.wfile.write(body)
                except OSError:
                    pass
                return
            self.send_error(503, "No ready notice service")

    if len(paths) != 2 or paths[0] == paths[1]:
        raise ValueError("Two distinct upstream ports are required.")
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
