"""Find connections in a pair of Vega airport traffic tables."""
import csv
import json
import sys


def plan(airports_path, flights_path, queries):
    with open(airports_path, encoding="utf-8", newline="") as airports:
        cities = {row["iata"]: row["city"] for row in csv.DictReader(airports)}
    # TODO load flights and rank itineraries
    return [None for _ in queries]


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8") as source:
        print(json.dumps(plan("airports.csv", "flights.csv", json.load(source))))
