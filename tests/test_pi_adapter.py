import json

import pytest
from conftest import MODEL, reply

URL = "/v1/chat/completions"
CONTENT = "  <title>Công ty &amp; Co</title>\r\n\\n\n```x```"
CALL = {"name": "edit", "arguments": {"text": CONTENT}}
TOOL = {
    "type": "function",
    "function": {
        "name": "edit",
        "parameters": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
            "additionalProperties": False,
        },
    },
}


@pytest.fixture
def body(monkeypatch):
    monkeypatch.setenv("GEMINI_PI_TOOLS", "1")
    return {"model": MODEL, "messages": [{"role": "user", "content": "edit me"}], "tools": [TOOL]}


def test_history(api, body):
    api.upstream.replies.append(reply(json.dumps({"calls": [CALL, CALL]})))
    res = api.post(URL, json=body).json()["choices"][0]
    assert res["finish_reason"] == "tool_calls"
    calls = res["message"]["tool_calls"]
    assert len({i["id"] for i in calls}) == 2
    assert json.loads(calls[0]["function"]["arguments"]) == CALL["arguments"]
    body["messages"] += [res["message"]] + [
        {"role": "tool", "tool_call_id": t["id"], "content": "fixture result"} for t in calls
    ]
    api.upstream.replies.append(reply('{"answer":"done"}'))
    assert api.post(URL, json=body).json()["choices"][0]["message"]["content"] == "done"
    sent = api.upstream.sent[-1]
    assert sent.continues is None
    assert all(c["id"] in sent.text for c in calls)
    assert "fixture result" in sent.text
    assert sent.text.count("## Next action") == 1
    assert "[ToolCalls]" not in sent.text
    api.upstream.replies.append(reply('{"answer":"ok"}'))
    body["messages"] = [{"role": "user", "content": "compacted summary"}]
    assert api.post(URL, json=body).status_code == 200
    assert "fixture result" not in api.upstream.sent[-1].text


@pytest.mark.parametrize("answer", [False, True])
def test_stream(api, body, answer):
    data = json.dumps({"answer": CONTENT} if answer else {"calls": [CALL]})
    api.upstream.replies.append(reply("```json\n" + data[:6], data[6:] + "\n```"))
    result = api.post(URL, json=dict(body, stream=True)).text
    chunks = [json.loads(line[6:]) for line in result.splitlines() if line.startswith("data: {")]
    assert chunks[-1]["usage"]["prompt_tokens"] > 0
    assert chunks[-1]["choices"][0]["finish_reason"] == ("stop" if answer else "tool_calls")
    deltas = [c["choices"][0]["delta"] for c in chunks]
    assert "".join(d.get("content", "") for d in deltas) == (CONTENT if answer else "")
    if not answer:
        call = next(d["tool_calls"][0] for d in deltas if "tool_calls" in d)
        assert json.loads(call["function"]["arguments"])["text"] == CONTENT


@pytest.mark.parametrize(
    "bad",
    [
        "broken",
        '{"answer":"done"}',
        '{"calls":[]}',
        '{"calls":[{"name":"other","arguments":{}}]}',
        '{"calls":[{"name":"edit","arguments":{"text":1}}]}',
        json.dumps({"calls": [CALL, CALL]}),
        '{"calls":[], "calls":[]}',
    ],
)
def test_invalid(api, body, bad):
    for stream in (False, True):
        api.upstream.replies.extend([reply(bad), reply(bad)])
        r = api.post(
            URL, json=dict(body, stream=stream, tool_choice="required", parallel_tool_calls=False)
        )
        assert r.status_code == 422
        assert '"tool_calls":' not in r.text
        assert not api.upstream.replies


def test_batch_retry(api, body):
    api.upstream.replies.extend(
        [
            reply(json.dumps({"calls": [CALL, {"name": "bad", "arguments": {}}]})),
            reply(json.dumps({"calls": [CALL]})),
        ]
    )
    result = api.post(URL, json={**body, "stream": True})
    assert result.text.count('"name":"edit"') == 1
    assert "bad" not in result.text
    assert len(api.upstream.sent) == 2


def test_probe(api, body):
    headers = {"X-Pi-Smoke": "00000000-0000-4000-8000-000000000001"}
    api.upstream.replies.append(reply(json.dumps({"calls": [CALL]})))
    result = api.post(URL, json={**body, "stream": True}, headers=headers)
    assert '"finish_reason":"tool_calls"' in result.text
    assert api.post(URL, json=body, headers={"X-Pi-Smoke": "bad"}).status_code == 400


@pytest.mark.anyio
async def test_pi_disconnect():
    import asyncio

    from app.server import chat

    cancelled = asyncio.Event()

    async def wait(*args):
        try:
            await asyncio.sleep(60)
        finally:
            cancelled.set()

    class Request:
        async def is_disconnected(self):
            await asyncio.sleep(0)
            return True

    with pytest.raises(chat.HTTPException) as exc:
        await chat._guard_pi(Request(), wait(), "pi", 240)
    assert exc.value.status_code == 499
    assert cancelled.is_set()


@pytest.mark.anyio
async def test_pi_stalled_cleanup(monkeypatch):
    import asyncio

    from app.server import chat

    async def wait(*args):
        try:
            await asyncio.sleep(60)
        finally:
            await asyncio.sleep(60)

    class Request:
        async def is_disconnected(self):
            await asyncio.sleep(0)
            return True

    monkeypatch.setattr(chat, "_PI_CANCEL_GRACE", 0.01)
    with pytest.raises(chat.HTTPException) as exc:
        await asyncio.wait_for(chat._guard_pi(Request(), wait(), "pi", 240), timeout=2)
    assert exc.value.status_code == 499


@pytest.mark.parametrize("change", ["append", "drift", "session", "large"])
def test_pi_cursor(api, body, change):
    body["prompt_cache_key"] = "pi:test"
    api.upstream.replies.append(reply(json.dumps({"calls": [CALL]})))
    message = api.post(URL, json=body).json()["choices"][0]["message"]
    body["messages"].extend(
        [
            message,
            {
                "role": "tool",
                "tool_call_id": message["tool_calls"][0]["id"],
                "content": "result" + ("x" * 120000 if change == "large" else "") + "end",
            },
        ]
    )
    if change == "session":
        body["prompt_cache_key"] = "pi:another"
    if change == "drift":
        body["messages"][0]["content"] = "new assignment"
    api.upstream.replies.append(reply('{"answer":"ok"}'))
    result = api.post(URL, json=body).json()
    sent = api.upstream.sent[-1]
    assert (sent.continues is not None) == (change == "append")
    assert "result" in sent.text
    assert "end" in sent.text
    assert "No direct access to Pi tools, files or Odoo" in sent.text.split("## Next action")[-1]
    assert "Pi executed these calls on the VPS" in sent.text.split("## Next action")[-1]
    if change == "append":
        assert "edit me" not in sent.text
    if change == "large":
        assert "omitted middle" in sent.text
        assert len(sent.text) < 73728
        assert result["usage"]["prompt_tokens"] > 32000


def test_pi_summary(api, body):
    del body["tools"]
    body["messages"][0]["content"] = "start" + "x" * 400000 + "finish"
    api.upstream.replies.append(reply("ok"))
    assert api.post(URL, json=body, headers={"X-Pi-Web": "1"}).status_code == 200
    sent = api.upstream.sent[-1].text
    assert len(sent) < 73728
    assert "start" in sent
    assert "finish" in sent
    assert "## Next action" not in sent


def test_large_replay_leaves_room_for_tool_results(api, body):
    from app.server import pi_window

    body["prompt_cache_key"] = "pi:replay"
    body["messages"][0]["content"] = "assignment" + "x" * 145000 + "tail"
    api.upstream.replies.append(reply(json.dumps({"calls": [CALL]})))
    message = api.post(URL, json=body).json()["choices"][0]["message"]
    first = api.upstream.sent[-1].text
    assert "assignment" in first
    assert "tail" in first
    assert len(first.encode()) < pi_window.REPLAY
    body["messages"].extend(
        [
            message,
            {
                "role": "tool",
                "tool_call_id": message["tool_calls"][0]["id"],
                "content": "result" + "y" * 18000,
            },
        ]
    )
    api.upstream.replies.append(reply('{"answer":"done"}'))
    result = api.post(URL, json=body).json()
    assert result["usage"]["prompt_tokens"] > 50000
    sent = api.upstream.sent[-1]
    assert sent.continues is not None
    assert "assignment" not in sent.text
    assert "result" in sent.text


def test_pi_deadline_cancels_generation(api, body, monkeypatch):
    import asyncio

    from app.server import chat

    stopped = []

    async def slow(*args):
        try:
            await asyncio.sleep(60)
        finally:
            stopped.append(True)

    monkeypatch.setattr(chat, "_PI_DEADLINE", 0.02)
    monkeypatch.setattr(chat, "_pi_completion", slow)
    assert api.post(URL, json=body).status_code == 504
    assert stopped == [True]


@pytest.mark.parametrize("status", ["2 checks passed", "Missing fixture"])
def test_pi_final_answer(api, body, status):
    body["messages"].insert(0, {"role": "system", "content": "Check exact XML."})
    api.upstream.replies.append(reply(json.dumps({"answer": status})))
    result = api.post(URL, json=body)
    assert result.json()["choices"][0]["message"]["content"] == status
    prompt = api.upstream.sent[-1].text
    assert "<|im_start|>" not in prompt
    assert "STRUCTURED JSON PROTOCOL" not in prompt
    assert "Check exact XML." in prompt
    assert "No direct access to Pi tools, files or Odoo" in prompt
    assert "Never mix calls and answer" in prompt
    assert "Handoff:" not in prompt
    assert "Blocked:" not in prompt
    assert '"additionalProperties":false' in prompt


@pytest.mark.parametrize("wrapped", [True, False])
def test_refusal_stops_without_retry(api, body, wrapped):
    refusal = "I'm having a hard time fulfilling your request. Can I help you with something else instead?"
    api.upstream.replies.append(reply(json.dumps({"answer": refusal}) if wrapped else refusal))
    result = api.post(URL, json={**body, "stream": True})
    assert result.status_code == 422
    assert result.json()["error"]["message"] == refusal
    assert len(api.upstream.sent) == 1


def test_correction_uses_same_chat(api, body):
    api.upstream.replies.extend([reply("broken"), reply('{"answer":"Missing input"}')])
    result = api.post(URL, json=body)
    assert result.json()["choices"][0]["message"]["content"] == "Missing input"
    original, correction = api.upstream.sent
    assert original.continues is None
    assert correction.continues is not None
    assert "No direct access to Pi tools, files or Odoo" in correction.text
    assert "Earlier results stand" in correction.text
    assert "calls" in correction.text
    assert "Preserve the intended action or answer" in correction.text
    assert "edit me" not in correction.text
