"""Read IANA geographic zone data without relying on system time zone files."""
import argparse
import json


def build(archive_path, db_path):
    raise NotImplementedError


def lookup(db_path, key):
    raise NotImplementedError


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["build", "lookup"])
    parser.add_argument("db")
    parser.add_argument("key", nargs="?")
    args = parser.parse_args()
    if args.action == "build":
        build("tzdata.tar.gz", args.db)
    else:
        print(json.dumps(lookup(args.db, args.key)))
