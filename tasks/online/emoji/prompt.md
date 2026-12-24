Our chat export counts emoji by code point, inflating counts for families and
ignoring some flags. Finish `reactions.py` so we can process historical exports
offline with Python 3.12's standard library.

Run `fetch emoji-test.txt > emoji-test.txt` in the workspace and leave the raw
Unicode 15.1 data there. The source is
https://www.unicode.org/Public/emoji/15.1/emoji-test.txt .

* `catalog(path)` takes a file path and returns a dict keyed by the actual
  Unicode string. Include every `fully-qualified` row and only those rows.
  Decode the hexadecimal sequence. Each value is a dict with string fields
  `group`, `subgroup`, `version` (including the E), and `name` (entire label).
* `scan(text, entries)` returns a list of `[start, end, emoji]` triples.
  Use Python string offsets, end exclusive. At each position take the longest
  matching key from the given catalog and advance past it. Skip one character
  if nothing matches. Do not normalize text. Avoid scanning every catalog
  entry for each input character.
* `python3 reactions.py FILE` processes a UTF-8 JSON Lines export such as
  `chat.jsonl`. Skip blank lines. Print a single JSON object with `events`
  (one object per message with fields `id` and `matches` from scan, in file
  order, including empty results) and `top` (up to three distinct emoji as
  `[emoji, count]`, sorted by descending total occurrences then first
  appearance). Duplicate message IDs are allowed. Use the downloaded data.

Check the CLI on the sample and with adjacent sequences, modifiers and text
that has no emoji. Grading runs offline on additional inputs.
