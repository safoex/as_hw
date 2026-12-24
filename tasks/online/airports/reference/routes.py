"""Find connections in a pair of Vega airport traffic tables."""
from collections import Counter, defaultdict
import csv
import json
import sys


def route(cities, graph, query):
    start, end = query["from"], query["to"]
    blocked = set(query.get("avoid", []))
    if any(code not in cities or code in blocked for code in (start, end)):
        return None
    if start == end:
        return {"path": [start], "cities": [cities[start]], "bottleneck": 0}

    # Work backwards. Each layer stores the maximum capacity for an exact
    # remaining leg count. Stop at the first layer reaching the origin.
    layers = [{end: float("inf")}]
    for _ in range(query["max_legs"]):
        prev = layers[-1]
        layer = {}
        for src, edges in graph.items():
            if src in blocked:
                continue
            best = max((min(n, prev[dst]) for dst, n in edges.items() if dst in prev), default=0)
            if best:
                layer[src] = best
        layers.append(layer)
        if start in layer:
            break
    else:
        return None

    # A weaker prefix can still tie after a later bottleneck. Use the same
    # final threshold at every step to break such ties lexicographically.
    capacity = layers[-1][start]
    path = [start]
    for suffix in reversed(layers[:-1]):
        path.append(min(v for v, n in graph[path[-1]].items()
                        if n >= capacity and suffix.get(v, 0) >= capacity))
    return {"path": path, "cities": [cities[v] for v in path], "bottleneck": capacity}


def plan(airports_path, flights_path, queries):
    with open(airports_path, encoding="utf-8", newline="") as airports:
        cities = {row["iata"]: row["city"] for row in csv.DictReader(airports)}
    graph = defaultdict(Counter)
    with open(flights_path, encoding="utf-8", newline="") as flights:
        for row in csv.DictReader(flights):
            src, dst, n = row["origin"], row["destination"], int(row["count"])
            if src in cities and dst in cities and src != dst and n > 0:
                graph[src][dst] += n
    return [route(cities, graph, query) for query in queries]


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8") as source:
        print(json.dumps(plan("airports.csv", "flights.csv", json.load(source))))
