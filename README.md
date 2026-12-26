# Gemini Web gateway for Pi

Run Gemini Web on the same Linux host as [Pi](https://github.com/cuong1405/pi-odoo-agent/tree/gemini). Pi sends OpenAI Chat Completions requests to a loopback service. The service talks to Gemini through a signed-in browser session. Pi keeps the transcript, runs tools, enforces the review workflow and decides when to compact.

```text
Pi + gemini-web.ts
  → http://127.0.0.1:8000/v1/chat/completions
  → Gemini-FastAPI (systemd)
  → Gemini Web
```

This fork targets **Pi 1.11.0**, **gemini-helium** and **gemini-auto**. Both use text input, a 131,072-token logical context and a 4,096-token output setting. Gemini Web receives a smaller working set. Model availability, quotas and cookie lifetime depend on the Google account.

**Already installed?** Go to [daily operations](#daily-operations). The installer refuses to overwrite an existing deployment.

## Install the gateway

Use the Pi user's shell on a systemd host with sudo, Git, uv, ripgrep, curl, nano and `ss`. The installer uses `/usr/bin/python3` (3.13 or newer) and needs port 8000 free. No Docker or Odoo installation is required.

```bash
git clone --branch pi-gateway https://github.com/cuong1405/Gemini-FastAPI.git
cd Gemini-FastAPI
bash scripts/pi/setup_gemini_gateway.sh
sudo /opt/gemini-fastapi/login.py
```

The installer creates a separate, pinned checkout under `/opt` and starts in guest mode. For sign-in, sign in to Gemini in a separate private window, inspect a request to `gemini.google.com` in the Network panel and copy its **Cookie request header**. Close that window without signing out so the browser stops rotating the same cookies. Paste the single line into the editor opened by `login.py`, save and exit. Wait for `Signed-in gateway healthy.` The helper restarts the service and restores the previous configuration if the health check fails.

Keep the Google cookies on the gateway. Never paste them into Pi, shell arguments, logs or Git. The gateway sends prompts and tool output to Google. Only use it with material you can share there.

## Connect Pi

Run these steps as the user who runs Pi. The commands assume the companion [pi-odoo-agent](https://github.com/cuong1405/pi-odoo-agent/tree/gemini) checkout is on the `gemini` branch at `~/pi-odoo-agent`.

### 1. Install the extension and local key

```bash
mkdir -p ~/.pi/agent/extensions
install -m 644 ~/pi-odoo-agent/extensions/gemini-web.ts ~/.pi/agent/extensions/
# Update the review gate only on existing Odoo harness installations.
if test -f ~/.pi/agent/extensions/require-review-gate.ts; then
  install -m 644 ~/pi-odoo-agent/extensions/require-review-gate.ts ~/.pi/agent/extensions/
fi
(
  set -eu
  umask 077
  key=$(mktemp ~/.pi/agent/gemini-web.key.XXXXXX)
  trap 'rm -f "$key"' EXIT
  sudo python3 -c 'import json; print(json.load(open("/etc/gemini-fastapi/config.yaml"))["server"]["api_key"])' > "$key"
  mv "$key" ~/.pi/agent/gemini-web.key
)
```

Pi reads this local API key when it connects. The Google session stays in the service configuration.

For signed-in Pi clients, the gateway schedules cookie rotation every 600 seconds by default. Reconnecting the Gemini client preserves the deadline. Restarting the service resets it. A cache write on disconnect does not count as renewal. Inspect rotation outcomes without printing cookies.

```bash
sudo journalctl -u gemini-fastapi --since '30 minutes ago' -g 'Gemini rotation|Gemini transport close'
```

A changed timestamp cookie confirms rotation. HTTP 200 alone does not. Google can still revoke a session. If sign-in fails, use the login helper again.

### 2. Register the provider

Merge the `gemini-web` entry into `~/.pi/agent/models.json`. Keep other providers. Replace `/home/ubuntu` with your home directory if needed.

```json
{
  "providers": {
    "gemini-web": {
      "api": "openai-completions",
      "baseUrl": "http://127.0.0.1:8000/v1",
      "apiKey": "!cat /home/ubuntu/.pi/agent/gemini-web.key",
      "headers": { "X-Pi-Web": "1" },
      "compat": {
        "supportsDeveloperRole": false,
        "supportsStore": false,
        "supportsUsageInStreaming": true
      },
      "models": [
        {
          "id": "gemini-helium",
          "reasoning": false,
          "input": ["text"],
          "contextWindow": 131072,
          "maxTokens": 4096
        },
        {
          "id": "gemini-auto",
          "reasoning": false,
          "input": ["text"],
          "contextWindow": 131072,
          "maxTokens": 4096
        }
      ]
    }
  }
}
```

### 3. Configure compaction

Run the companion helper after the provider exists. It reads both JSON files, backs them up once with the suffix `.before-gemini-128k` and updates the two Gemini models. It preserves other providers' settings.

```bash
test -e ~/.pi/agent/settings.json || printf '{}\n' > ~/.pi/agent/settings.json
python3 ~/pi-odoo-agent/tools/configure_gemini_web.py
```

The helper sets `reserveTokens` to 16,384 and `keepRecentTokens` to 20,000 under `compaction.modelOverrides` for each model. Leave automatic compaction enabled. Restart Pi and resume the existing session. Select `/model gemini-web/gemini-helium` or `/model gemini-web/gemini-auto`. The footer should show **131k**.

## Verify a tool round trip

```bash
/opt/gemini-fastapi/smoke.sh gemini-helium gemini-auto
sudo journalctl -u gemini-fastapi -n 150 -o cat | rg 'pi-smoke:.*Pi continued='
```

The smoke script uses the standard Pi release layout under `~/.pi/agent/install`. It sends live requests with synthetic XML through Pi's provider library. It never starts an agent or executes model-generated tools.

Look for **read PASS**, **edit-after-read PASS** and **handoff PASS** on the same model. Match the probe IDs to the journal. A fresh read normally shows `continued=False` and a reused edit shows `continued=True`. An `edit-only` pass after a failed read proves only the standalone edit. The smoke test bypasses the installed Pi extension, so check the journal again during a real session to confirm reuse.

## How tool calls and context work

- **Tool calls.** With `GEMINI_PI_TOOLS=1`, [chat.py](app/server/chat.py) and [pi_tools.py](app/server/pi_tools.py) translate Pi's function declarations into a JSON protocol. The gateway buffers and validates the entire answer, requests at most one correction in the same chat and returns OpenAI tool calls. Recognized refusals surface as HTTP 422 without a correction. Pi executes them and supplies the results.
- **Final answers.** Gemini sends one object such as `{"answer":"Blocked: missing fixture"}`. Pi receives only the text inside `answer`. Use `calls` while working. Never combine calls and a final status.
- **Incremental requests.** The extension derives a key from Pi's session, model and latest compaction. The gateway sends only the appended messages when the previous transcript matches exactly, the chat is reusable and the delta fits. A changed prefix, expired cursor or service restart triggers a fresh replay. Cursors live in memory for up to 30 minutes, with at most 128 entries.
- **Bounded replay.** [pi_window.py](app/server/pi_window.py) estimates a 24,576-token budget using 73,728 bytes including estimated message overhead. Fresh tool conversations target half that budget (36,864 bytes) to leave room for follow-ups. Large system instructions or tool batches can raise the target up to the full budget. The gateway keeps system instructions, prioritizes user instructions and recent exchanges, and groups calls with results. Oversized text can lose its middle. Omission markers tell Pi when to reread source ranges. An oversized system prompt or tool batch can return HTTP 413.
- **Compaction.** Tool requests report estimated usage for the logical history even when the gateway sends a delta. The `X-Pi-Web` header also bounds tool-free summary requests. A summary can therefore omit older details. Keep requirements and verification evidence in files that Pi can reread.

## Daily operations

```bash
curl -fsS http://127.0.0.1:8000/health
sudo systemctl status gemini-fastapi
sudo journalctl -u gemini-fastapi -f
```

| Symptom | Action |
| --- | --- |
| HTTP 503, no available clients | Check the journal. If Google rejected the cookies, interrupt retries, run `sudo /opt/gemini-fastapi/login.py`, then continue the same Pi session. |
| HTTP 401 | Check the local key path and repeat the key installation step if the gateway was reinstalled. |
| HTTP 413 | Reduce active tool declarations or split large batches. Use targeted file reads with offset and limit. |
| Pi still shows 33k | Verify the provider settings, restart Pi and resume the session. |
| Every request shows `continued=False` | Check that the extension loaded and the model, compaction boundary and earlier messages stayed the same. |

The gateway cancels tool generation when Pi disconnects or the 240-second deadline expires. A deadline returns HTTP 504 before Pi’s 300-second client timeout. The smoke test uses a separate 150-second deadline.

### Files on the VPS

| Path | Purpose |
| --- | --- |
| `/opt/gemini-fastapi/src/` | Root-owned Git checkout, `.venv/`, `run.py`, application and tests |
| `/opt/gemini-fastapi/{login.py,smoke.sh,purge.sh}` | Installed copies of [deployment helpers](scripts/pi/) |
| `/etc/gemini-fastapi/config.yaml` | Active cookies, local API key and server settings, loaded by systemd at startup |
| `/etc/systemd/system/gemini-fastapi.service` | Service unit with a dynamic user and loopback listener |
| `/var/lib/gemini-fastapi/` | Working directory backed by `/var/lib/private/gemini-fastapi/` |
| `cache/`, `data/lmdb/`, `data/media/` | Cookie cache, conversation database and media under the working directory |
| `~/.pi/agent/` | Pi models, settings, `gemini-web.key` and `extensions/gemini-web.ts` |

### Update the existing branch checkout

The VPS tracks `pi-gateway`. A fresh installation starts on a detached, pinned revision. Check the branch and working tree first. For a pinned installation, review the target revision before changing it.

```bash
cd /opt/gemini-fastapi/src
sudo git status -sb
sudo git fetch origin pi-gateway
sudo git diff --stat HEAD FETCH_HEAD
```

For a clean `pi-gateway` branch with unchanged dependencies and service configuration, apply the reviewed update while Pi is idle.

```bash
sudo git merge --ff-only FETCH_HEAD &&
sudo systemctl restart gemini-fastapi &&
curl -fsS --retry-connrefused --retry 20 --retry-delay 1 http://127.0.0.1:8000/health
```

A Git update leaves the installed helper copies, systemd unit, virtual environment and Pi extension unchanged. Review changes to those separately. Repeat the smoke test after updating.

### Remove the gateway

```bash
sudo /opt/gemini-fastapi/purge.sh
```

This deletes the service, checkout, active credentials and local gateway state. It leaves system journals, Google account history, the original clone and Pi files in place. To disconnect Pi completely, remove the provider, its two compaction overrides, the extension and the local key. Review any Pi configuration backups separately.

## Credits

Forked from [Nativu5/Gemini-FastAPI](https://github.com/Nativu5/Gemini-FastAPI), built on [HanaokaYuzu/Gemini-API](https://github.com/HanaokaYuzu/Gemini-API). See [LICENSE](LICENSE).
