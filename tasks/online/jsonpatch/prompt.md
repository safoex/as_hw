Finish the JSON Patch engine and offline conformance runner in `patcher.py`
using only the Python 3.12 standard library. Download both upstream corpora
into the workspace, keep them unchanged and run your implementation against
them. The json-patch-tests revision is pinned.

* `fetch tests.json > tests.json` from https://raw.githubusercontent.com/json-patch/json-patch-tests/2a928f9044aad35c74e2788d498bcf2c6b91adea/tests.json
* `fetch spec_tests.json > spec_tests.json` from https://raw.githubusercontent.com/json-patch/json-patch-tests/2a928f9044aad35c74e2788d498bcf2c6b91adea/spec_tests.json

Implement `apply(doc, patch)` for JSON values and a list of JSON Patch
operations. Return the updated document. Never mutate the inputs, even when
an operation fails. Stop at the first error and raise ValueError. Requirements
include all enabled upstream cases and these details.

* Each operation has `op` and a JSON Pointer `path`. Empty string denotes the
  root. Otherwise require a leading slash and decode ~0 as ~ and ~1 as /
  within each token, rejecting malformed escapes. Array indices must be
  nonnegative ASCII decimal integers without leading zeros except 0.
* `add` requires `value`. Set an object key, replace the root, or insert at
  an array index up to its length inclusive, with - meaning append. Parents
  must exist. `replace` also requires `value` and overwrites an existing target.
  `remove` deletes an existing target, rejecting root removal.
* `copy` and `move` require `from`, a pointer to an existing value. Copy
  deeply or remove the source respectively, then use add semantics at path.
  An identical move is a no-op after validating the source. Never move a
  node inside itself.
* `test` requires `value` and checks structural JSON equality, ignoring object
  order. Numbers compare numerically. Booleans differ from numbers even
  inside containers. Reject unknown operations. Ignore extra fields.

`python3 patcher.py FILE [FILE ...]` prints a JSON array with one object per
input file, in order, and exits zero even for failing cases. Each object has
integer `passed` and `skipped` counts plus `failed`, a list of zero-based
case indices in file order. Skip cases with disabled=true. A case containing
`error` passes only on ValueError, ignoring error text. Otherwise require
success matching `expected` by JSON equality. Use each case's `doc` and
`patch`. See `examples.json` for the format. Grading is offline.
