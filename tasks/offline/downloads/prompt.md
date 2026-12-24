Finish the small in-memory artifact service in `downloads.py` so clients can
resume interrupted downloads. Use Python 3.12 and the standard library only.
This is an offline WSGI exercise. Do not start a server. `demo.py` issues a
request in process.

Keep `make_app(catalog)`. Its argument maps exact PATH_INFO strings to tuples of
(payload bytes, MIME type, strong quoted ETag). Use the supplied catalog without
modifying it. Return a WSGI callable which calls start_response exactly once
with a standard HTTP status string and a list of string header pairs, then
returns an iterable of bytes. Follow this service contract in order.

1. Only GET and HEAD are supported. Other methods return 405 with
   `Allow: GET, HEAD`. A missing path returns 404. Both have an empty body
   and Content-Length 0. QUERY_STRING does not participate in lookup.
2. On known paths include ETag and `Accept-Ranges: bytes` on all responses.
   If HTTP_IF_NONE_MATCH is * or a comma-separated list matching the current
   ETag, return 304 with no body and no Content-Length. Ignore spaces around
   list elements and the uppercase weak prefix W/ for this comparison. ETags
   contain no commas or whitespace. Check this before ranges.
3. HEAD always ignores ranges. GET honors HTTP_RANGE only if HTTP_IF_RANGE is
   absent or equals the exact strong ETag. Otherwise serve the whole payload.
   Only `bytes=N-M`, `bytes=N-`, and `bytes=-K` are supported, using ASCII
   nonnegative decimal integers of up to 18 digits, inclusive offsets, and case-sensitive
   `bytes=`. Ignore malformed, multiple, whitespace-containing, or other-unit
   ranges, returning the normal full response.
4. Clamp M to the last byte. A suffix -K requests up to the last K bytes.
   For a syntactically valid range, an empty payload, start outside the
   payload, end before start, or suffix of zero gives 416 with
   `Content-Range: bytes */SIZE`, Content-Length 0 and no body. Otherwise give
   206 with `Content-Range: bytes START-END/SIZE` even if it covers all bytes.
5. The normal response is 200. On 200 and 206 include the catalog MIME type in
   Content-Type and the selected byte count in Content-Length. Return exactly
   the selected bytes for GET, no body for HEAD. Send Content-Range only on 206
   and 416. Never send duplicate header names.

Test the interactions between validators, ranges, and methods before finishing.
