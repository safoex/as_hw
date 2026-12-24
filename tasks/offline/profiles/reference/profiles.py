"""Read one build profile from an INI-like file."""
import json
import re
import sys
from functools import cache
from pathlib import Path

NAME = r"[A-Za-z_][A-Za-z0-9_-]*"
HEADER = re.compile(rf"\[\s*({NAME})\s*(?::\s*({NAME})\s*)?\]")
REF = re.compile(rf"\$\{{(?:({NAME})\.)?({NAME})\}}")


class ProfileError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def parse(text):
    sections = {}
    current = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            match = HEADER.fullmatch(line)
            if not match:
                raise ProfileError("syntax")
            section, parent = match.groups()
            if section in sections:
                raise ProfileError("duplicate")
            current = {}
            sections[section] = parent, current
        else:
            key, sep, value = line.partition("=")
            key = key.strip()
            if current is None or not sep or not re.fullmatch(NAME, key):
                raise ProfileError("syntax")
            if key in current:
                raise ProfileError("duplicate")
            current[key] = value.strip()
    return sections


def resolve(text: str, name: str) -> dict[str, str]:
    sections = parse(text)
    expanding = set()

    @cache
    def templates(section):
        stack = []
        seen = set()
        while section:
            if section not in sections:
                raise ProfileError("missing")
            if section in seen:
                raise ProfileError("cycle")
            seen.add(section)
            section, values = sections[section]
            stack.append(values)
        result = {}
        for values in reversed(stack):
            result.update(values)
        return result

    @cache
    def expand(section, key):
        if (section, key) in expanding:
            raise ProfileError("cycle")
        if key not in templates(section):
            raise ProfileError("missing")
        expanding.add((section, key))
        value = templates(section)[key]
        result = []
        i = 0
        while i < len(value):
            if value.startswith("$$", i):
                result.append("$")
                i += 2
            elif value.startswith("${", i):
                match = REF.match(value, i)
                if not match:
                    raise ProfileError("syntax")
                target, field = match.groups()
                result.append(expand(target or section, field))
                i = match.end()
            else:
                result.append(value[i])
                i += 1
        expanding.remove((section, key))
        return "".join(result)

    return {key: expand(name, key) for key in templates(name)}


if __name__ == "__main__":
    try:
        print(json.dumps(resolve(Path(sys.argv[1]).read_text(), sys.argv[2]), sort_keys=True))
    except ProfileError as exc:
        sys.exit(exc.code)
