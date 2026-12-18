---
name: dev-servers
description: "Coordinates loopback development servers across agents with a shared port and process registry. Use to pick a free port, start or register a local preview, identify which thread owns a listener, verify a service, or tear down an owned test server. Triggers: 'start a dev server', 'what is on this port?', 'show the preview', 'stop my test server'."
---

# Development servers

Never stop an unknown listener or repurpose a user's running instance. Use an isolated worktree, scratch data and a loopback bind. For DSH, choose a separate `DSH_HOME` before running any profile command. Never copy a live profile, sign-in token, private records or external integrations into a test instance.

Run the following from this skill directory. The registry is shared by local agents, not a reservation service.

1. Run `python3 scripts/dev_servers.py next --bare` for a candidate in 8216–8299. Run `python3 scripts/dev_servers.py check PORT` immediately before starting. Exit 0 is free, 1 stale, 2 busy, 3 outside the band. On any uncertainty, do not take the port. If the bind races another process, choose again.
2. Start the app in a managed background job with an explicit port. Confirm its actual listener belongs to that job and verify a meaningful response, not just a running wrapper. Keep sign-in material out of replies and logs shared with others.
3. Run `python3 scripts/dev_servers.py register --thread 'Preview' --harness dsh --app preview --path "$APP_DIR" --port PORT` with the actual owner, absolute path and port. Verify `python3 scripts/dev_servers.py list --json`. The listener PID may differ from the launcher PID.
4. Share the loopback URL only. Remote access needs explicit approval, private transport and a separate check of the app's allowed origins. Never take over an existing route.
5. Stop only your own job, verify its listener is gone, then `python3 scripts/dev_servers.py unregister --port PORT`. Recheck the registry. Leave a review server running only when needed and tell the user how to stop it. Do not restart a main service as part of a preview.
