#!/usr/bin/env python3
"""Shared registry of running local dev servers at ~/.agents/dev_servers.md.

Every command is idempotent and safe to run concurrently from several agents.
"""

from __future__ import annotations

import argparse
import errno
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass, fields
from pathlib import Path

REGISTRY = Path(os.environ.get("DEV_SERVERS_REGISTRY", Path.home() / ".agents" / "dev_servers.md"))

COLUMNS = ["Thread", "Harness", "App", "Path", "PID", "Port"]

HEADER = """# Dev servers

Live local development servers, one row per listening port. Written by the
`dev-servers` skill; see `scripts/dev_servers.py`.

Rows are claims, not proof. A row whose PID is dead or no longer listening on
its port is stale — `dev_servers.py prune` removes those.
"""


@dataclass
class Entry:
    thread: str
    harness: str
    app: str
    path: str
    pid: int
    port: int

    def row(self) -> str:
        cells = [
            cell(self.thread),
            cell(self.harness),
            cell(self.app),
            cell(self.path),
            str(self.pid),
            str(self.port),
        ]
        return "| " + " | ".join(cells) + " |"


def cell(value: str) -> str:
    """Escape a value for a markdown table cell."""
    return str(value).replace("|", "\\|").replace("\n", " ").strip() or "-"


def uncell(value: str) -> str:
    return value.replace("\\|", "|").strip()


def listeners(port: int) -> list[int]:
    """PIDs listening on a TCP port, via lsof. Empty when the port is free."""
    lsof = shutil.which("lsof")
    if not lsof:
        raise SystemExit("Install lsof before checking or registering ports")
    proc = subprocess.run(
        [lsof, "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"],
        capture_output=True,
        text=True,
        check=False,
    )
    return [int(line) for line in proc.stdout.split() if line.strip().isdigit()]


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError as exc:
        return exc.errno == errno.EPERM
    return True


def is_live(entry: Entry) -> bool:
    """A row is live only if its PID is running AND still owns its port.

    The port check matters because PIDs are recycled: a dead server's number
    can be reused by an unrelated process, and a bare liveness check would
    then report a phantom server as healthy.
    """
    if not pid_alive(entry.pid):
        return False
    holders = listeners(entry.port)
    return not holders or entry.pid in holders


def parse(text: str) -> list[Entry]:
    entries: list[Entry] = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [uncell(c) for c in re.split(r"(?<!\\)\|", line)[1:-1]]
        if len(cells) != len(COLUMNS):
            continue
        if cells[0] in ("Thread", "") or set(cells[0]) <= {"-", ":"}:
            continue
        try:
            entries.append(
                Entry(cells[0], cells[1], cells[2], cells[3], int(cells[4]), int(cells[5]))
            )
        except ValueError:
            continue
    return entries


def render(entries: list[Entry]) -> str:
    out = [HEADER, ""]
    out.append("| " + " | ".join(COLUMNS) + " |")
    out.append("| " + " | ".join("---" for _ in COLUMNS) + " |")
    for entry in sorted(entries, key=lambda e: e.port):
        out.append(entry.row())
    if not entries:
        out.append("")
        out.append("_No dev servers registered._")
    return "\n".join(out) + "\n"


def mutate(fn):
    """Read-modify-write the registry under an exclusive lock.

    The lock file is separate from the registry because the write replaces the
    registry inode, which would drop a lock held on it.
    """
    REGISTRY.parent.mkdir(parents=True, exist_ok=True)
    lock_path = REGISTRY.with_suffix(".lock")
    with open(lock_path, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        text = REGISTRY.read_text() if REGISTRY.exists() else ""
        entries = parse(text)
        result, entries = fn(entries)
        tmp = tempfile.NamedTemporaryFile(
            "w", dir=REGISTRY.parent, prefix=".dev_servers.", suffix=".tmp", delete=False
        )
        try:
            tmp.write(render(entries))
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp.close()
            os.replace(tmp.name, REGISTRY)
        except BaseException:
            os.unlink(tmp.name)
            raise
        return result


def read_entries() -> list[Entry]:
    if not REGISTRY.exists():
        return []
    return parse(REGISTRY.read_text())


def cmd_register(args: argparse.Namespace) -> int:
    pid = args.pid
    if pid is None:
        holders = listeners(args.port)
        if not holders:
            print(
                f"Nothing is listening on port {args.port} yet. Start the server "
                f"first, or pass --pid explicitly.",
                file=sys.stderr,
            )
            return 1
        pid = holders[0]

    entry = Entry(
        thread=args.thread,
        harness=args.harness,
        app=args.app,
        path=str(Path(args.path).resolve()),
        pid=pid,
        port=args.port,
    )

    def apply(entries: list[Entry]) -> tuple[Entry, list[Entry]]:
        kept = [e for e in entries if e.port != entry.port and is_live(e)]
        return entry, kept + [entry]

    mutate(apply)
    print(f"Registered {entry.app} on port {entry.port} (pid {entry.pid}).")
    return 0


def cmd_unregister(args: argparse.Namespace) -> int:
    def apply(entries: list[Entry]) -> tuple[int, list[Entry]]:
        kept, dropped = [], 0
        for e in entries:
            match = (args.port is not None and e.port == args.port) or (
                args.pid is not None and e.pid == args.pid
            )
            if match:
                dropped += 1
            else:
                kept.append(e)
        return dropped, kept

    dropped = mutate(apply)
    print(f"Removed {dropped} entr{'y' if dropped == 1 else 'ies'}.")
    return 0


def cmd_prune(_: argparse.Namespace) -> int:
    def apply(entries: list[Entry]) -> tuple[list[Entry], list[Entry]]:
        live = [e for e in entries if is_live(e)]
        dead = [e for e in entries if e not in live]
        return dead, live

    dead = mutate(apply)
    for e in dead:
        print(f"Pruned stale: {e.app} port {e.port} (pid {e.pid}).")
    print(f"Pruned {len(dead)} stale entr{'y' if len(dead) == 1 else 'ies'}.")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    entries = read_entries()
    if args.json:
        payload = [{**asdict(e), "live": is_live(e)} for e in entries]
        print(json.dumps(payload, indent=2))
        return 0
    if not entries:
        print("No dev servers registered.")
        return 0
    width = {c: len(c) for c in COLUMNS}
    rows = []
    for e in entries:
        row = [e.thread, e.harness, e.app, e.path, str(e.pid), str(e.port)]
        row.append("live" if is_live(e) else "STALE")
        rows.append(row)
        for col, value in zip(COLUMNS, row):
            width[col] = max(width[col], len(value))
    header = "  ".join(c.ljust(width[c]) for c in COLUMNS) + "  STATUS"
    print(header)
    print("-" * len(header))
    for row in rows:
        print("  ".join(v.ljust(width[c]) for c, v in zip(COLUMNS, row)) + "  " + row[-1])
    return 0


LOOPBACK_BAND = range(8216, 8300)
TAILNET_OFFSET = 100


def in_band(port: int) -> bool:
    return port in LOOPBACK_BAND


def band_warning(port: int) -> str:
    return (
        f"Port {port} is outside the loopback band "
        f"{LOOPBACK_BAND.start}-{LOOPBACK_BAND.stop - 1}. Pick one inside it "
        f"(`next` finds the first free one); its tailnet twin is the port plus "
        f"{TAILNET_OFFSET}."
    )


def cmd_check(args: argparse.Namespace) -> int:
    holders = listeners(args.port)
    registered = [e for e in read_entries() if e.port == args.port]

    if not holders and not registered:
        if not in_band(args.port):
            print(f"Port {args.port}: free, but do not use it. {band_warning(args.port)}")
            return 3
        print(
            f"Port {args.port}: free, unregistered. Safe to use. "
            f"Tailnet twin: {args.port + TAILNET_OFFSET}."
        )
        return 0

    if holders and registered:
        owner = registered[0]
        print(
            f"Port {args.port}: IN USE by a registered server.\n"
            f"  {owner.app} — thread {owner.thread!r} ({owner.harness}), "
            f"pid {owner.pid}, path {owner.path}\n"
            f"Do not kill or restart it unless that thread is yours and the "
            f"human asked. Pick another port."
        )
        return 2

    if holders and not registered:
        print(
            f"Port {args.port}: IN USE by an UNREGISTERED process (pid "
            f"{', '.join(str(p) for p in holders)}).\n"
            f"Owner unknown — assume it is the human's. Pick another port."
        )
        return 2

    owner = registered[0]
    print(
        f"Port {args.port}: registered to {owner.app} (pid {owner.pid}) but "
        f"nothing is listening — stale row. Run `prune`, then reuse the port."
    )
    return 1


def tailnet_routed_ports() -> set[int]:
    """Tailnet ports that `tailscale serve` already routes; empty when tailscale is absent."""
    try:
        out = subprocess.run(
            ["tailscale", "serve", "status", "--json"],
            capture_output=True, text=True, timeout=5, check=False,
        ).stdout
        return {int(p) for p in json.loads(out).get("TCP", {})}
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return set()


def cmd_next(args: argparse.Namespace) -> int:
    """First loopback-band port that is free, unregistered, and whose tailnet twin is unrouted."""
    taken = {e.port for e in read_entries()}
    routed = tailnet_routed_ports()
    for port in LOOPBACK_BAND:
        if port in taken or listeners(port) or port + TAILNET_OFFSET in routed:
            continue
        print(port if args.bare else f"{port}  (tailnet twin {port + TAILNET_OFFSET})")
        return 0
    print(
        f"No free port in {LOOPBACK_BAND.start}-{LOOPBACK_BAND.stop - 1}; run "
        f"`prune`, shut down a server you own, or remove a dangling "
        f"`tailscale serve` route.",
        file=sys.stderr,
    )
    return 2


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("register", help="record a running server (replaces any row on that port)")
    p.add_argument("--thread", required=True, help="agent thread/session name")
    p.add_argument("--harness", required=True, help="dsh, claude-code, codex, opencode, human, ...")
    p.add_argument("--app", required=True, help="app name")
    p.add_argument("--path", default=os.getcwd(), help="repo or worktree path (default: cwd)")
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--pid", type=int, help="listening pid (default: resolve from the port)")
    p.set_defaults(func=cmd_register)

    p = sub.add_parser("unregister", help="remove rows by port or pid")
    p.add_argument("--port", type=int)
    p.add_argument("--pid", type=int)
    p.set_defaults(func=cmd_unregister)

    p = sub.add_parser("list", help="show registered servers and whether each is live")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("check", help="is a port safe to use (0 yes, 1 stale row, 2 in use, 3 outside the band)")
    p.add_argument("port", type=int)
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("next", help="first free port in the loopback band")
    p.add_argument("--bare", action="store_true", help="print only the number")
    p.set_defaults(func=cmd_next)

    p = sub.add_parser("prune", help="drop rows whose process is gone")
    p.set_defaults(func=cmd_prune)

    args = parser.parse_args()
    if args.command == "unregister" and args.port is None and args.pid is None:
        parser.error("unregister needs --port or --pid")
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
