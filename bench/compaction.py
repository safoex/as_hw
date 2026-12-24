"""B. Bound old history without another inference request.

An exchange is the assistant message and *all* corresponding tool replies.
Keep complete recent exchanges, even if they alone exceed the trigger.
"""
import json

from . import base
from .openrouter import post_chat

TRIGGER = 10_240
KEEP = 3
TARGET = 768
MIN_SAVING = 512
BYTES_PER_TOKEN = 3.5


def estimate(value):
    """Estimate only unmetered content. Actual accounting always uses provider data."""
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return round(len(text.encode("utf-8", "replace")) / BYTES_PER_TOKEN)


def clip(text, size):
    """Preserve both the operation and its outcome, including trailing errors."""
    data = text.encode("utf-8", "replace")
    if len(data) <= size:
        return text
    left = (size - 5) // 2
    return data[:left].decode(errors="ignore") + " ... " + data[-(size - 5 - left):].decode(errors="ignore")


def snippet(text, limit):
    return clip(" ".join(str(text).split()), limit)


def note(number, exchange):
    assistant, *replies = exchange
    lines = [f"Step {number} " + snippet(assistant.get("content") or "", 140)]
    for call, reply in zip(assistant["tool_calls"], replies, strict=True):
        fn = call["function"]
        args = fn.get("arguments") or ""
        if fn["name"] == "bash":
            try:
                args = json.loads(args)["command"]
            except (TypeError, ValueError, KeyError):
                pass
        output = reply["content"]
        if fn["name"] == "get_tool_info" and output.startswith("### "):
            output = "Documentation retrieved. Request again for details."
        lines.append(f"{fn['name']} {snippet(args, 210)} -> {snippet(output, 310)}")
    return clip("\n".join(lines), 950)


class History:
    def __init__(self, system, prompt, tools, log):
        self.prefix = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
        self.tools = tools
        self.log = log
        self.recent = []
        self.notes = ""
        self.archived = 0

    def messages(self):
        messages = list(self.prefix)
        if self.notes:
            messages.append({"role": "user", "content": self.notes})
        for exchange in self.recent:
            messages.extend(exchange)
        return messages

    def append(self, exchange, prompt_tokens):
        # The previous prompt includes the immutable prefix, schemas and all prior
        # messages. Use a byte estimate for the newest exchange and as a fallback.
        before = prompt_tokens or estimate([self.tools, self.messages()])
        size = before + estimate(exchange)
        self.recent.append(exchange)
        if size < TRIGGER or len(self.recent) <= KEEP:
            return

        old = self.recent[:-KEEP]
        archived = self.archived + len(old)
        header = f"Condensed steps 1–{archived}. Prior observations only. Files persist. Recheck details as needed.\n"
        previous = self.notes.partition("\n")[2]
        new = [note(i, step) for i, step in enumerate(old, self.archived + 1)]
        content = "\n".join(part for part in [previous, *new] if part)
        summary = header + clip(content, int(TARGET * BYTES_PER_TOKEN) - len(header.encode()))
        # Quoted code and escapes can expand when serialized into chat messages.
        while estimate(summary) > TARGET:
            summary = clip(summary, int(len(summary.encode()) * 0.9))
        saved = estimate([self.notes, old]) - estimate(summary)
        if saved < MIN_SAVING:
            return
        self.recent = self.recent[-KEEP:]
        self.notes, self.archived = summary, archived
        self.log({"kind": "compaction", "after_turn": archived + KEEP,
                  "archived_turns": archived, "kept_turns": KEEP, "estimated_before": size,
                  "estimated_saved": saved, "estimated_summary": estimate(summary), "summary": summary})


def run(*, toolbox=None, chat=None, **kwargs):
    if toolbox is None:
        raise ValueError("Compaction trials use the skills toolset")
    return base.run(toolbox=toolbox, chat=chat or post_chat, history_factory=History, **kwargs)
