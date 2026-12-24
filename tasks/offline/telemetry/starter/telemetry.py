"""First reader prototype. Assumes complete frames and printable payloads."""
FLAG = b"\x7e"


def encode(channel: int, payload: bytes) -> bytes:
    data = bytes([channel, len(payload)]) + payload
    return FLAG + data + bytes([sum(data) % 256]) + FLAG


class Decoder:
    def __init__(self):
        self.rejected = 0

    def feed(self, chunk: bytes) -> list[tuple[int, bytes]]:
        records = []
        for body in chunk.split(FLAG)[1:-1]:
            if len(body) >= 3:
                records.append((body[0], body[2:-1]))
        return records

    def finish(self):
        pass
