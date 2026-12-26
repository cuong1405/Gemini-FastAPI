# Pi gateway on Linux

Set `GEMINI_PI_TOOLS=1` for Pi tool translation on the OpenAI Chat Completions route.
Each tool turn sends the full Pi history to a fresh Gemini conversation. Responses
are buffered and validated before any tool calls reach Pi. Invalid batches get one
retry. Token counts are estimates. Pi executes tools and controls compaction.

## Standalone deployment

On a systemd host with sudo, Python 3.13+, uv, git, ripgrep, curl and nano, run
`bash scripts/pi/setup_gemini_gateway.sh` as the Pi user. It installs a pinned
revision under `/opt/gemini-fastapi`, bound to loopback, initially in guest mode.
Use `sudo /opt/gemini-fastapi/login.py` for local sign-in. Keep the Google session
and gateway key private. Only the gateway needs the Google session.

Run `/opt/gemini-fastapi/smoke.sh gemini-auto gemini-helium` as the Pi user.
This uses the Pi provider library and synthetic XML. It sends live requests
without starting an agent or executing model-generated commands. Match each
probe ID with `sudo journalctl -u gemini-fastapi`. A standalone edit after a
failed read checks only that tool and cannot pass the full round trip.

## Pi settings

Use a custom `gemini-web` provider with API `openai-completions`, base URL
`http://127.0.0.1:8000/v1`, and the local gateway key. Disable developer-role
and store support. The tested text models are `gemini-auto` and `gemini-helium`.
Use a 32768-token context estimate and 4096 output tokens. Pi 1.11 supports
`compaction.modelOverrides` keyed by full provider/model ID. Start with
8192 for both `reserveTokens` and `keepRecentTokens` on these two models.

## Removal

`sudo /opt/gemini-fastapi/purge.sh` removes the standalone service, gateway
configuration and local gateway state. Remove separately configured Pi credentials
and model entries yourself. System journals and Google account history remain.
