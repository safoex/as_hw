"""Read one build profile from an INI-like file."""
import json
import sys
from pathlib import Path


class ProfileError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def resolve(text: str, name: str) -> dict[str, str]:
    current = None
    profiles = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            current = line[1:-1]
            profiles[current] = {}
        else:
            key, value = line.split("=", 1)
            profiles[current][key.strip()] = value.strip()
    if name not in profiles:
        raise ProfileError("missing")
    return profiles[name]


if __name__ == "__main__":
    try:
        print(json.dumps(resolve(Path(sys.argv[1]).read_text(), sys.argv[2]), sort_keys=True))
    except ProfileError as exc:
        sys.exit(exc.code)
