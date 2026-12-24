"""Framing for arbitrarily chunked streams of sensor readings."""
FLAG = 0x7E
ESC = 0x7D
MAX_BODY = 258


def encode(channel: int, payload: bytes) -> bytes:
    if not 0 <= channel <= 15 or len(payload) > 255:
        raise ValueError("invalid channel or payload length")
    data = bytes([channel, len(payload)]) + payload
    frame = bytearray([FLAG])
    for b in data + bytes([sum(data) % 256]):
        if b in (FLAG, ESC):
            frame.extend((ESC, b ^ 0x20))
        else:
            frame.append(b)
    frame.append(FLAG)
    return bytes(frame)


class Decoder:
    def __init__(self):
        self.rejected = 0
        self._reset(False)

    def _reset(self, active):
        self.active = active
        self.body = bytearray()
        self.escaped = False
        self.bad = False

    def _close(self, records):
        body = self.body
        if self.escaped or self.bad:
            self.rejected += 1
        elif body:
            if (len(body) >= 3 and body[0] <= 15 and len(body) == 3 + body[1]
                    and sum(body[:-1]) % 256 == body[-1]):
                records.append((body[0], bytes(body[2:-1])))
            else:
                self.rejected += 1

    def feed(self, chunk: bytes) -> list[tuple[int, bytes]]:
        records = []
        for b in chunk:
            if b == FLAG:
                self._close(records)
                self._reset(True)
                continue
            if not self.active or self.bad:
                continue
            if self.escaped:
                self.escaped = False
                if b not in (0x5E, 0x5D):
                    self.bad = True
                    continue
                b ^= 0x20
            elif b == ESC:
                self.escaped = True
                continue
            if len(self.body) == MAX_BODY:
                self.bad = True
            else:
                self.body.append(b)
        return records

    def finish(self):
        if self.body or self.bad or self.escaped:
            self.rejected += 1
        self._reset(False)
