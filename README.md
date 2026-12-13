# donsFitnessPal

A self-hosted, family-friendly fitness & nutrition tracker. Built to be *fast and easy* —
no login, no clunky menus, smart food entry powered by a local LLM.

## Quick start

```bash
./run.sh
```

Then open http://localhost:8000 (or http://YOUR_COMPUTER_IP:8000 from your phone on the same Wi-Fi).

## Configuration

Edit `config.yaml` (or copy it to `config.local.yaml` for machine-specific overrides):

- **LLM**: point `llm.base_url` at any OpenAI-compatible server (Basalt, Ollama, LM Studio).
- **Profiles**: add/remove family members under `profiles`.
- **Server**: host/port. Default binds `0.0.0.0` so other devices on your LAN can connect.

See `USER_GUIDE.md` for full documentation (usage, backups, switching LLMs, remote access).

## Status

Under active development — see the project plan for phases.