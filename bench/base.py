"""One chat loop for both the original bash-only and catalog configurations."""
from collections import deque
import hashlib
import json
import time

from .openrouter import post_chat, usage

CAPABILITIES = "You have access to ONE tool: `bash` — which executes shell commands and returns stdout/stderr."
SYSTEM_PROMPT = """\
You are a coding agent. Your job is to help the user with programming tasks.

{capabilities}

Workflow:
1. Plan what needs to be done.
2. Use `bash` to read files, run commands, write code, etc.
3. After gathering enough information or completing the task, give your final answer in natural language.
4. To finish, reply with a regular message (no tool call).

Be concise. Explain what you're doing before each command."""

TOOLS = [{
    "type": "function",
    "function": {
        "name": "bash",
        "description": "Execute a shell command and return the output.",
        "parameters": {
            "type": "object",
            "properties": {"command": {"type": "string", "description": "The bash command to execute."}},
            "required": ["command"],
        },
    },
}]


def _call_key(call):
    """Ignore provider IDs and JSON formatting, but preserve command text exactly."""
    fn = call["function"]
    args = fn.get("arguments")
    try:
        args = json.loads(args)
    except (TypeError, ValueError):
        pass
    return hashlib.sha256(json.dumps([fn["name"], args], sort_keys=True).encode()).digest()


class LoopGuard:
    """Match complete exchanges so a new edit or changed test result breaks a cycle."""
    warning = ("Loop detected: the same tool calls returned identical results three times. "
               "Check the current state before editing again. Try a different action or finish.")

    def __init__(self):
        self.recent = deque(maxlen=12)
        self.blocked = set()
        self.ignored = 0

    def observe(self, keys, replies):
        if self.blocked:
            if all(key in self.blocked for key in keys):
                self.ignored += 1
                return "stop" if self.ignored >= 4 else "block"
            self.blocked.clear()
            self.recent.clear()
            self.ignored = 0
        signature = tuple((key, hashlib.sha256(reply["content"].encode("utf-8", "replace")).digest())
                          for key, reply in zip(keys, replies, strict=True))
        self.recent.append(signature)
        history = list(self.recent)
        for size in range(1, len(history) // 3 + 1):
            cycle = history[-size:]
            if history[-3 * size:] == cycle * 3:
                self.blocked = {key for step in cycle for key, _ in step}
                return "warn"


def invoke(name, args, toolbox, run_bash):
    if name != "bash":
        return toolbox.call(name, args) if toolbox else f"Error: unknown tool '{name}'"
    if not isinstance(args, dict) or not isinstance(args.get("command"), str):
        return "Error calling bash: expected a command string"
    if "\0" in args["command"]:
        return "Error calling bash: command contains a null byte"
    return run_bash(args["command"])


def dispatch(call, toolbox, run_bash, mode, request):
    fn = call["function"]
    name = fn["name"]
    try:
        args = json.loads(fn.get("arguments"))
        error = None
    except (ValueError, TypeError) as exc:
        args, error = None, f"Error calling {name}: {exc}"

    def execute():
        if error:
            return error
        try:
            return invoke(name, args, toolbox, run_bash)
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            if not mode or isinstance(exc, TimeoutError) and time.monotonic() >= request["deadline"]:
                raise
            return f"Error calling {name}: {exc}"

    if not mode:
        return execute()
    if mode == "E":
        from .fold import run_fold_tool_call
        return run_fold_tool_call(call=call, toolbox=toolbox, execute=execute, **request)
    from . import policy
    # The discovery wrapper still dispatches calls, including get_tool_info.
    box = getattr(toolbox, "toolbox", toolbox)
    if mode == "C":
        decision = policy.classify(name, args, box)
        return policy.apply(decision, name, args, execute, box)
    from concurrent.futures import ThreadPoolExecutor
    from . import classifier
    # Only the classifier is concurrent. Keep workspace operations in their original order.
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(classifier.classify, call=call, **request)
        try:
            initial = execute()
        finally:
            decision, event = future.result()
            box.log(event)
    return policy.apply(decision, name, args, execute, box, first=initial)


def run(*, prompt, model, api_key, base_url, run_bash, record, max_turns, deadline, toolbox=None,
        chat=None, history_factory=None, tool_policy=None):
    if tool_policy not in (None, "C", "D", "E") or tool_policy and toolbox is None:
        raise ValueError("Tool policies require the skills toolset and mode C, D or E")
    system, tools = SYSTEM_PROMPT.format(capabilities=CAPABILITIES), TOOLS
    if toolbox is not None:
        system = SYSTEM_PROMPT.format(
            capabilities="Use the relevant specialized tools first. Use bash for implementation and as a fallback.",
        ) + "\n\n" + toolbox.guide
        tools = [*toolbox.schemas, *TOOLS]
    history = history_factory(system, prompt, tools, toolbox.log) if history_factory else None
    messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
    send = chat or post_chat
    guard = LoopGuard()
    for turn in range(1, max_turns + 1):
        payload = {"model": model, "messages": history.messages() if history else list(messages),
                   "tools": tools, "tool_choice": "auto", "temperature": 0.1, "max_tokens": 4096}
        request = dict(api_key=api_key, base_url=base_url, deadline=deadline, payload=payload)
        response = send(**request)
        choice = response["choices"][0]
        msg = choice["message"]
        calls = msg.get("tool_calls") or []
        metrics = usage(response)
        record({"turn": turn, "usage": metrics, "content": msg.get("content") or "", "tool_calls": calls})
        if time.monotonic() >= deadline:
            raise TimeoutError("agent deadline exceeded")
        if not calls:
            return "length" if choice.get("finish_reason") == "length" else "finished"

        # Only the final reply for each call enters the main history or compactor.
        exchange = [msg]
        keys = [_call_key(call) for call in calls]
        skipped = []
        changed = False
        for key, call in zip(keys, calls, strict=True):
            if not changed and key in guard.blocked:
                skipped.append(call["id"])
                result = "Skipped repeated call. " + guard.warning
            else:
                # A new edit can make a later test in the same batch meaningful.
                changed = True
                result = dispatch(call, toolbox, run_bash, tool_policy, dict(request, chat=send))
            exchange.append({"role": "tool", "tool_call_id": call["id"], "content": result})
        action = guard.observe(keys, exchange[1:])
        if (action or skipped) and toolbox is not None:
            toolbox.log({"kind": "loop", "turn": turn, "action": action or "block",
                         "tool_call_ids": skipped or [call["id"] for call in calls]})
        if action == "stop":
            return "loop"
        if action == "warn":
            exchange[-1]["content"] += "\n" + guard.warning
        if history:
            if turn < max_turns:
                history.append(exchange, metrics["input_tokens"])
        else:
            messages.extend(exchange)
    return "turn_limit"
