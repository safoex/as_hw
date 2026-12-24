from wsgiref.util import setup_testing_defaults

from downloads import make_app

catalog = {"/preview": (b"example!", "text/plain", '"edition-1"')}
env = {"PATH_INFO": "/preview", "HTTP_RANGE": "bytes=3-5"}
setup_testing_defaults(env)
body = make_app(catalog)(env, print)
print(b"".join(body))  # expect b'mpl'
