A sensor reader loses messages when serial reads split frames. Fix both sides of
`telemetry.py` offline, using Python 3.12 and its standard library. The included
`replay.py` exercises the public API on one small capture.

The wire format uses hexadecimal byte values throughout this description.

* A frame begins and ends with flag 7e. Adjacent frames may share a flag or
  have multiple flags between them. The unescaped body consists of one byte of
  channel (0..15 decimal), one byte of payload length (0..255 decimal), exactly
  that many payload bytes, then one checksum byte (sum of all previous unescaped
  body bytes modulo 256).
* In the **whole body**, replace each 7e by 7d 5e and each 7d by 7d 5d. No other
  escape is legal. Flags themselves are never escaped. For example channel 1
  with payload b"~" becomes `7e 01 01 7d 5e 80 7e`.
* `encode(channel: int, payload: bytes) -> bytes` emits one complete frame.
  Raise ValueError for out-of-range channel or payload length.
* Each new `Decoder()` has `rejected = 0`. Its `feed(chunk: bytes)` returns a
  list of (channel, payload bytes) tuples in arrival order for valid frames
  **closed in that call**. Chunks may be empty or split anywhere. Ignore all
  bytes before the first flag and empty bodies between flags.
* Each nonempty invalid body increments rejected once at its closing flag.
  This includes illegal or dangling escapes, bad checksum, channel, or length.
  A raw flag always delimits, even immediately after 7d. Resume decoding at
  that same flag. Discard overlong bodies without buffering unbounded data,
  even if the closing flag has not arrived yet.
* `finish()` counts a pending nonempty unterminated body as one rejection,
  resets to looking for the first flag, and keeps the cumulative rejection
  count. Repeated finish calls without input have no additional effect.

Try round trips, arbitrary chunk boundaries, and recovery after corrupt frames.
