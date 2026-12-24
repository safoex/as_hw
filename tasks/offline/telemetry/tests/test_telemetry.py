import tracemalloc
import unittest

from telemetry import Decoder, encode


def frame(channel, payload, length=None):
    if length is None:
        length = len(payload)
    body = bytes([channel, length]) + payload
    body += bytes([sum(body) % 256])
    return b"~" + body.replace(b"}", b"}]").replace(b"~", b"}^") + b"~"


class FramingTests(unittest.TestCase):
    def test_wire_vectors(self):
        for channel, payload in [(0, b""), (1, b"~"), (15, b"}~" * 63),
                                 (0, b"x" * 125), (0, b"|"), (0, b"}"),
                                 (8, bytes(range(255)))]:
            with self.subTest(channel=channel, length=len(payload)):
                packet = encode(channel, payload)
                self.assertIs(type(packet), bytes)
                self.assertEqual(packet, frame(channel, payload))

    def test_encoder_limits(self):
        for channel, payload in [(-1, b""), (16, b""), (1, b"x" * 256)]:
            with self.subTest(channel=channel), self.assertRaises(ValueError):
                encode(channel, payload)

    def test_every_split_and_shared_flags(self):
        first = frame(3, b"~}abc")
        stream = first + frame(0, b"}")[1:]
        expected = [(3, b"~}abc"), (0, b"}")]
        for split in range(len(stream)):
            decoder = Decoder()
            self.assertEqual(decoder.feed(b"noise}" + stream[:split]),
                             expected[:int(split >= len(first))])
            self.assertEqual(decoder.feed(b""), [])
            tail = decoder.feed(stream[split:] + b"~~")
            self.assertEqual(tail, expected[int(split >= len(first)):])
            self.assertIs(type(tail[-1][1]), bytes)
            decoder.finish()
            self.assertEqual(decoder.rejected, 0)

    def test_byte_at_a_time_and_independent_instances(self):
        cases = [(15, b"~" * 255), (1, b""), (3, b"\x00\xff}" * 42)]
        stream = b"".join(frame(*case) for case in cases)
        one, two = Decoder(), Decoder()
        self.assertEqual(two.feed(b"~\x02"), [])
        self.assertEqual([item for b in stream for item in one.feed(bytes([b]))], cases)
        self.assertEqual(two.feed(b"\x00\x02~"), [(2, b"")])
        self.assertEqual((one.rejected, two.rejected), (0, 0))

    def test_reject_and_recover_at_same_flag(self):
        decoder = Decoder()
        for i, bad in enumerate([
            b"~\x00~", frame(1, b"ok", 1), frame(16, b""),
            b"~\x00\x00\x00}~", b"~\x00\x00}\x20~",
            b"~\x04\x00\x05~", b"~}~", b"~}x}x~",
        ]):
            self.assertEqual(decoder.feed(bad[:-1]), [])
            self.assertEqual(decoder.rejected, i)
            self.assertEqual(decoder.feed(frame(1, b"ok")), [(1, b"ok")])
            self.assertEqual(decoder.rejected, i + 1)

    def test_finish_resets_sync_without_erasing_count(self):
        decoder = Decoder()
        for i, partial in enumerate([b"noise", b"~}", b"~\x00\x00\x00", b"~~~}q"]):
            self.assertEqual(decoder.feed(partial), [])
            decoder.finish()
            decoder.finish()
            self.assertEqual(decoder.rejected, i)
            self.assertEqual(decoder.feed(frame(1, b"ok")[1:]), [])
            decoder.finish()
            self.assertEqual(decoder.rejected, i)

    def test_unterminated_garbage_is_bounded(self):
        decoder = Decoder()
        block = bytes(range(32)) * 256
        decoder.feed(b"~")
        tracemalloc.start()
        try:
            baseline = tracemalloc.get_traced_memory()[0]
            for _ in range(128):
                self.assertEqual(decoder.feed(block), [])
            retained = tracemalloc.get_traced_memory()[0] - baseline
        finally:
            tracemalloc.stop()
        self.assertLess(retained, 256 * 1024, "buffer grew with a 1 MiB invalid body")
        self.assertEqual(decoder.rejected, 0)
        self.assertEqual(decoder.feed(frame(0, b"")), [(0, b"")])
        self.assertEqual(decoder.rejected, 1)
