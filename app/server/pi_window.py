"""Bound Gemini Web replay independently of Pi's logical transcript."""

import hashlib
import json
import time
from collections import OrderedDict
from dataclasses import dataclass

from fastapi import HTTPException

from app.models import AppMessage, ConversationInStore
from app.server.pi_tools import NEXT_ACTION
from app.utils.helper import text_from_message

LIMIT = 24576 * 3
REPLAY = LIMIT // 2
MIN_HISTORY = 12 * 1024


def size(messages):
    total = 0
    last = None
    for last in messages:
        total += 80 + len(text_from_message(last).encode())
    if last and last.tool_call_id:
        total += len(NEXT_ACTION.encode()) + 32
    return total


def digest(messages):
    h = hashlib.sha256()
    for m in messages:
        h.update(m.model_dump_json(exclude_none=True).encode())
        h.update(b"\n")
    return h.digest()


@dataclass
class Cursor:
    count: int
    prefix: bytes
    used: int
    expires: float
    conversation: ConversationInStore


_cache: OrderedDict[str, Cursor] = OrderedDict()


def take(key, model, messages):
    cur = _cache.pop(key, None)
    if (
        cur
        and cur.expires > time.monotonic()
        and cur.conversation.model == model
        and cur.count < len(messages)
        and digest(messages[: cur.count]) == cur.prefix
    ):
        delta = messages[cur.count :]
        if cur.used + size(delta) <= LIMIT:
            return cur, delta
    return None, None


def remember(key, messages, used, conversation):
    if key and key.startswith("pi:") and len(key) <= 128:
        _cache[key] = Cursor(
            len(messages), digest(messages), used, time.monotonic() + 1800, conversation
        )
        if len(_cache) > 128:
            _cache.popitem(last=False)


def clip(text, budget):
    raw = text.encode()
    if len(raw) <= budget:
        return text
    marker = f"\n[Pi omitted middle of {len(raw)} bytes. Re-read required ranges with offset and limit.]\n"
    half = max(1, (budget - len(marker.encode())) // 2)
    return raw[:half].decode(errors="ignore") + marker + raw[-half:].decode(errors="ignore")


def window(messages, roles, *, replay=False):
    # Leave half the chat for deltas. Large tool catalogs need extra room:
    # never truncate declarations or reject a previously valid system prompt.
    system = sum(size([m]) for m in messages if m.role == "system")
    limit = min(LIMIT, max(REPLAY, system + MIN_HISTORY)) if replay else LIMIT
    if size(messages) <= limit:
        return messages
    # Keep system instructions verbatim. Group each assistant with all its results.
    selected = {i: m for i, m in enumerate(messages) if m.role == "system"}
    groups = []
    users = []
    for i, role in enumerate(roles):
        if i in selected:
            continue
        if role == "user":
            users.append(i)
        if role == "tool" and groups:
            groups[-1].append(i)
        else:
            groups.append([i])
    remaining = limit - system - 512
    reserve = remaining // 2
    if not groups or remaining < 2048:
        raise HTTPException(413, "Pi system and tools exceed Gemini replay budget")
    # Reserve room for the newest exchange before adding earlier task instructions.
    for i in dict.fromkeys(users[-1:] + users[:1] + users[-3:-1][::-1]):
        if i == groups[-1][0]:
            continue
        budget = min(8192, remaining - reserve)
        if budget < 512:
            break
        m = messages[i]
        if size([m]) > budget:
            m = shortened(m, budget - 80, False)
        selected[i] = m
        remaining -= size([m])
    for group in reversed(groups):
        if group[0] in selected:
            continue
        batch = [messages[i] for i in group]
        if size(batch) > remaining:
            fixed = sum(
                size([messages[i]]) for i in group if roles[i] == "assistant" and len(group) > 1
            )
            count = len(group) - int(bool(fixed))
            share = (remaining - fixed) // max(count, 1) - 80
            if share < 512:
                if group == groups[-1]:
                    if limit < LIMIT:
                        return window(messages, roles)
                    raise HTTPException(413, "Pi tool batch too large. Split the calls.")
                break
            batch = [
                messages[i]
                if fixed and i == group[0]
                else shortened(messages[i], share, roles[i] == "tool")
                for i in group
            ]
        selected.update(zip(group, batch, strict=True))
        remaining -= size(batch)
        if remaining < 512:
            break
    marker = AppMessage(
        role="system",
        content=f"Pi replay shortened. {len(messages) - len(selected)} earlier messages omitted. Verify progress from task state and files. Read large files in small ranges.",
    )
    result = (
        [m for m in selected.values() if m.role == "system"]
        + [marker]
        + [selected[i] for i in sorted(selected) if selected[i].role != "system"]
    )
    if size(result) > limit:
        raise HTTPException(413, "Pi replay exceeds Gemini budget")
    return result


def shortened(m, budget, tool):
    if size([m]) <= budget + 80:
        return m
    if isinstance(m.content, list) and any(p.type != "text" for p in m.content):
        raise HTTPException(413, "Split large Pi attachment requests")
    text = text_from_message(m)
    if tool:
        obj = json.loads(text)
        obj["result"] = clip(obj["result"], (budget - 300) // 2)
        text = json.dumps(obj, ensure_ascii=False)
    else:
        text = clip(text, budget)
    return m.model_copy(update={"content": text})
