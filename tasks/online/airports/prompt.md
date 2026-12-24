We have historical airline traffic and need to choose itinerary suggestions.
Complete `routes.py` using Python 3.12's standard library. In the workspace run
both commands below and keep the original files unchanged for offline use.

* `fetch airports.csv > airports.csv` from https://cdn.jsdelivr.net/npm/vega-datasets@2.9.0/data/airports.csv
* `fetch flights.csv > flights.csv` from https://cdn.jsdelivr.net/npm/vega-datasets@2.9.0/data/flights-airport.csv

Implement `plan(airports_path, flights_path, queries)` and the CLI
`python3 routes.py QUERIES.json`, which uses the two local CSV files, reads
a JSON array like `requests.json`, and prints plan's result as JSON. Work with
other CSVs having the same columns too. Codes are case-sensitive strings.

1. Use airport `iata` as the key. Flights are directed. Ignore self-loops and
   rows with an unknown endpoint. Sum positive integer `count` values across
   duplicate edges, ignoring nonpositive rows.
2. Each query has `from`, `to`, `max_legs` (0 through 4) and an optional
   `avoid` array. Exclude all listed airports, even endpoints. Return null for
   unknown endpoints or if no valid path exists within the leg limit.
3. Prefer the fewest legs, then the greatest bottleneck (the minimum edge
   count on that path), then the lexicographically smallest full list of codes.
   A trip to the same known, allowed airport has zero legs and bottleneck 0.
4. Return a list in query order. Each non-null entry has `path` (all codes,
   including endpoints), `cities` (corresponding city fields in path order),
   and integer `bottleneck`.

Check real and synthetic routes. Be mindful that enumerating all paths in a
dense hub network can consume a lot of memory. Grading is offline.
