Build an offline time zone picker catalog in `tz_catalog.py` using Python
3.12's standard library. Run `fetch tzdata.tar.gz > tzdata.tar.gz` in the
workspace and leave the archive intact. The source is IANA's 2024a release
at https://data.iana.org/time-zones/releases/tzdata2024a.tar.gz .

Implement `build(archive_path, db_path)`. Read the UTF-8 members below as
data. Ignore blank lines and lines beginning with #. Create a SQLite database
or rebuild the catalog tables if they already exist, keeping unrelated tables.
Use these columns and primary keys.

* `countries(code TEXT PRIMARY KEY, name TEXT)` from `iso3166.tab`.
* `zones(zone TEXT PRIMARY KEY, lat REAL, lon REAL)` from `zone1970.tab`.
  Convert signed ±DDMM±DDDMM or ±DDMMSS±DDDMMSS coordinates to signed decimal
  degrees, preserving at least six decimal places of precision. The last,
  optional comment column is irrelevant.
* `coverage(zone TEXT, code TEXT, PRIMARY KEY(zone,code))`. Record every
  country in each zone's comma-separated list. Declare foreign keys to both
  parent tables.
* `aliases(alias TEXT PRIMARY KEY, zone TEXT)` from `backward` lines of the
  form `Link TARGET ALIAS` separated by whitespace, possibly followed by a
  comment. Only include links targeting a zone in `zones` directly. Declare
  a foreign key to that zone.

`lookup(db_path, key)` accepts a zone or alias, case-sensitive. Return None
for an unknown key. Otherwise return a dict with `zone` (canonical), `lat`,
`lon` and `countries` (list of [code, name] pairs sorted by code). Lookups
must work from the database alone.

Support `python3 tz_catalog.py build DB` using the local tarball and
`python3 tz_catalog.py lookup DB KEY` printing one JSON result. Try the keys
in `sample.txt`. Grading uses the real archive and other valid, smaller
archives of the same format, offline.
