"""Expect [(1, b'~'), (2, b'')] and one rejection across this capture."""
from telemetry import Decoder

if __name__ == "__main__":
    reader = Decoder()
    records = []
    for part in ["aa 7e 01", "01 7d", "5e 80 7e 01 7e", "02 00 02 7e"]:
        records.extend(reader.feed(bytes.fromhex(part)))
    reader.finish()
    print(records, reader.rejected)
