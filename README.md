# Development servers

Coordinate local preview ports across threads on Linux or macOS. This portable edition includes the shared registry, not any machine-specific deployment, service restart or authentication scripts.

## Install

Install Python 3.10+ and `lsof`. Link this directory as `~/.agents/skills/dev-servers` if free. From this directory run `python3 scripts/dev_servers.py next --bare` and `python3 scripts/dev_servers.py list`. The first registration creates `~/.agents/dev_servers.md`; override `DEV_SERVERS_REGISTRY` for an isolated test. Tailscale is optional.
