# Pi deployment scripts

Follow the [Pi gateway setup and operations guide](../../README.md) for installation, sign-in, model settings, context management, smoke tests and removal.

| Source | Installed command |
| --- | --- |
| `setup_gemini_gateway.sh` | Run once from this checkout as the Pi user |
| `login_gemini_gateway.py` | `sudo /opt/gemini-fastapi/login.py` |
| `test_gemini_gateway.sh` | `/opt/gemini-fastapi/smoke.sh gemini-helium gemini-auto` |
| `purge_gemini_gateway.sh` | `sudo /opt/gemini-fastapi/purge.sh` |
