"""In-memory WSGI artifact service with single byte ranges."""
from http import HTTPStatus
import re


def select_range(value, size):
    match = re.fullmatch(r"bytes=([0-9]{0,18})-([0-9]{0,18})", value)
    if not match or not any(match.groups()):
        return None
    left, right = match.groups()
    if left:
        start = int(left)
        end = min(int(right), size - 1) if right else size - 1
    else:
        start, end = max(0, size - int(right)), size - 1
    return start, end


def make_app(catalog):
    def application(environ, start_response):
        headers = []

        def send(status, body=b""):
            if status != 304:
                headers.append(("Content-Length", str(len(body))))
            start_response(f"{status} {HTTPStatus(status).phrase}", headers)
            return [] if method == "HEAD" else [body]

        method = environ["REQUEST_METHOD"]
        if method not in ("GET", "HEAD"):
            headers.append(("Allow", "GET, HEAD"))
            return send(405)
        path = environ["PATH_INFO"]
        if path not in catalog:
            return send(404)
        data, mime, tag = catalog[path]
        headers.extend([("ETag", tag), ("Accept-Ranges", "bytes")])
        validators = environ.get("HTTP_IF_NONE_MATCH", "").split(",")
        if any(v.strip().removeprefix("W/") in ("*", tag) for v in validators):
            return send(304)

        if method == "GET" and environ.get("HTTP_IF_RANGE", tag) == tag:
            size = len(data)
            selection = select_range(environ.get("HTTP_RANGE", ""), size)
            if selection:
                start, end = selection
                if start > end:
                    headers.append(("Content-Range", f"bytes */{size}"))
                    return send(416)
                headers.extend([("Content-Type", mime),
                                ("Content-Range", f"bytes {start}-{end}/{size}")])
                return send(206, data[start:end + 1])
        headers.append(("Content-Type", mime))
        return send(200, data)
    return application
