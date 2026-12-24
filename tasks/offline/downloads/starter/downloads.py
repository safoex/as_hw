"""A prototype artifact service."""


def make_app(catalog):
    def application(environ, start_response):
        path = environ["PATH_INFO"]
        if path not in catalog:
            start_response("404 Not Found", [("Content-Length", "0")])
            return []
        data, mime, tag = catalog[path]
        start_response("200 OK", [
            ("ETag", tag),
            ("Content-Type", mime),
            ("Content-Length", str(len(data))),
        ])
        return [data]

    return application
