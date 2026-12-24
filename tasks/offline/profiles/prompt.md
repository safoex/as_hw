Finish the build-profile resolver in `profiles.py`. Use Python 3.12 and its
standard library offline. The public API is `resolve(text: str, name: str) ->
dict[str, str]`. Keep the supplied `ProfileError` class and CLI.

The file is case-sensitive. Ignore blank lines and lines whose first non-space
character is #. Whitespace around names, keys, values and delimiters is ignored.
Names and keys match `[A-Za-z_][A-Za-z0-9_-]*`. A section header is `[name]`
or `[name : parent]`, with at most one parent, possibly declared later. Inside a
section, split assignments at the first =. Empty values are valid. Additional
equals signs and # characters in values are literal. A line starting with [
must be a complete header. Each section may be declared only once, and each
key at most once per section.

Resolve only the requested section. A child inherits all ancestor **templates**
before applying its own overrides. Expand each effective value left to right.

* `${key}` uses the requested section's effective key, including overrides even
  when this placeholder was inherited. `${section.key}` switches to the named
  section's effective key, including that section's own local expansion context.
  References can point forward and can nest through other keys.
* `$$` becomes a single literal dollar. A single dollar not followed by $ or {
  is literal. Never scan substituted text a second time. Placeholder names
  must match the name grammar above, with no inside whitespace.
* For `example.ini` and name `demo`, the value of `dir` is `out/test`,
  `origin` is `out/main`, and `literal` is the string `${branch}`.

On error raise `ProfileError` with its `.code` set as follows.

* `syntax` for malformed header, assignment, or assignment outside a section
  and `duplicate` for repeated sections or keys. Parse the entire file first,
  including unrelated sections, reporting the first such error in file order.
* During resolution use `syntax` for a malformed placeholder, `missing` for
  unknown sections, parents or keys, and `cycle` for inheritance or reference
  loops. Resolve placeholders only in values needed by the result. Unused
  sections and shadowed values may contain resolution errors. If several
  resolution errors exist, any encountered one is acceptable.

Check the sample and add your own cases for shadowing, escaping, and cycles.
