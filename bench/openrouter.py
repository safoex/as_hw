"""One OpenRouter transport and one accounting convention for both agents."""
import json
import os
from pathlib import Path
import re
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

BASE_URL = "https://openrouter.ai/api/v1"
ROOT = Path(__file__).resolve().parents[1]


def read_key(key_file=None):
    if not key_file:
        if key := os.environ.get("OPENROUTER_API_KEY", "").strip():
            return key
        pointer = ROOT / ".key-file"
        key_file = pointer.read_text().strip() if pointer.exists() else ".env"
        key_file = ROOT / key_file
    path = Path(key_file).expanduser()
    if path.is_file():
        for line in path.read_text().splitlines():
            match = re.match(r"""^\s*(?:export\s+)?OPENROUTER_API_KEY\s*=\s*['"]?([^#'"\s]+)""", line)
            if match:
                return match.group(1)
    raise RuntimeError("Set OPENROUTER_API_KEY or supply --key-file PATH to a dotenv file")


def _request(url, api_key, timeout, data=None):
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    request = Request(url, data=data, headers=headers)
    with urlopen(request, timeout=timeout) as response:
        result = json.load(response)
    if "error" in result:
        error = result["error"]
        raise RuntimeError(f"OpenRouter {error.get('code')}: {error.get('message')}")
    return result


def check_models(models, api_key):
    """Check the account's own catalog, without generating tokens."""
    catalog = _request(f"{BASE_URL}/models/user", api_key, 20)["data"]
    available = {m["id"]: m.get("supported_parameters", []) for m in catalog}
    issues = {}
    for model in models:
        if model not in available:
            issues[model] = "unavailable in OpenRouter account catalog"
        elif "tools" not in available[model]:
            issues[model] = "does not advertise tool calling"
    return issues


def post_chat(*, api_key, base_url, payload, deadline):
    body = json.dumps(payload).encode()
    for attempt in range(3):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("agent deadline exceeded")
        try:
            response = _request(f"{base_url}/chat/completions", api_key, min(180, remaining), body)
        except HTTPError as exc:
            with exc:
                if exc.code not in (429, 502, 503, 504) or attempt == 2:
                    raise RuntimeError(f"OpenRouter HTTP {exc.code}: {exc.read(500).decode(errors='replace')}") from None
                retry = exc.headers.get("Retry-After", "")
                delay = int(retry) if retry.isdigit() else 2 ** attempt
                time.sleep(min(delay, max(0, deadline - time.monotonic())))
            continue
        if not response.get("choices") or not response["choices"][0].get("message"):
            raise RuntimeError("OpenRouter returned no assistant message")
        return response


def usage(response):
    u = response.get("usage") or {}
    return {
        "input_tokens": u.get("prompt_tokens"),
        "cache_tokens": (u.get("prompt_tokens_details") or {}).get("cached_tokens"),
        "output_tokens": u.get("completion_tokens"),
        "reasoning_tokens": (u.get("completion_tokens_details") or {}).get("reasoning_tokens"),
        "cost_usd": u.get("cost"),
        "provider": response.get("provider"),
        "model_id": response.get("model"),
    }
