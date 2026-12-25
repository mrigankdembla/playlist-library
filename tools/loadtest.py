#!/usr/bin/env python3
"""Load test the local app: python3 tools/loadtest.py [users [spread_seconds]]

Starts its own server on a temporary library with YouTube and Claude replaced by
stand-ins, then has N simulated users arrive at the same moment. Each one loads the
page, the library and the job status; one in twenty also moves a video.
"""
import asyncio
import json
import os
import resource
import socket
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

SCRIPTS = str(Path(__file__).resolve().parent.parent / "scripts")
VIDEOS = 500
TIMEOUT = 30

SERVER = """
import sys, time; sys.path.insert(0, sys.argv[1]); import app, playlist
playlist.ask_claude = lambda *a, **k: ('{}', 0)
playlist.ytdlp = lambda *a, **k: None
app.main(['--no-open'])
"""


def raise_file_limit():
    hard = resource.getrlimit(resource.RLIMIT_NOFILE)[1]
    for limit in (30000, 20000, 10000, 4096):
        try:
            resource.setrlimit(resource.RLIMIT_NOFILE, (limit, hard))
            return
        except (ValueError, OSError):
            continue


def library():
    videos = {f"v{n:010d}": {"id": f"v{n:010d}", "title": f"Video {n} " + "x" * 60, "channel": "Channel",
                             "category": f"Category {n % 8}", "playlists": {"PLload": [n]}, "available": True,
                             "published": "2026-06-01", "duration": 900, "description": "d" * 500}
              for n in range(VIDEOS)}
    return {"playlists": {"PLload": {"id": "PLload", "title": "Load", "kind": "topic"}}, "videos": videos}


async def call(port, method, path, body=b""):
    started = time.perf_counter()

    async def go():
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        try:
            writer.write((f"{method} {path} HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\nX-Playlist: 1\r\n"
                          f"Content-Length: {len(body)}\r\n\r\n").encode() + body)
            data = await reader.read()
            return data.split(b" ", 2)[1] == b"200"
        finally:
            writer.close()

    why = "bad reply"
    try:
        ok = await asyncio.wait_for(go(), TIMEOUT)
    except (OSError, asyncio.TimeoutError, IndexError) as e:
        ok, why = False, f"{type(e).__name__} {getattr(e, 'errno', '') or ''}".strip()
    return path, ok, time.perf_counter() - started, None if ok else why


async def user(port, n, delay):
    await asyncio.sleep(delay)
    out = [await call(port, "GET", path) for path in ("/", "/library", "/job")]
    if n % 20 == 0:
        body = json.dumps({"video": f"v{n % VIDEOS:010d}", "category": "Moved"}).encode()
        out.append(await call(port, "POST", "/move", body))
    return out


async def run(port, users, over):
    everyone = (user(port, n, over * n / users) for n in range(users))
    return [r for rows in await asyncio.gather(*everyone) for r in rows]


def measure(users, over=0):
    with tempfile.TemporaryDirectory() as home, socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        Path(home, "library.json").write_text(json.dumps(library()))
        env = {**os.environ, "PLAYLIST_LIBRARY": home, "PLAYLIST_PORT": str(port), "PYTHONDONTWRITEBYTECODE": "1"}
        server = subprocess.Popen([sys.executable, "-c", SERVER, SCRIPTS], env=env, preexec_fn=raise_file_limit,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):
                try:
                    socket.create_connection(("127.0.0.1", port), 0.2).close()
                    break
                except OSError:
                    time.sleep(0.05)
            started = time.perf_counter()
            results = asyncio.run(run(port, users, over))
            wall = time.perf_counter() - started
            alive = asyncio.run(call(port, "GET", "/job"))[1]
            peak = subprocess.run(["ps", "-o", "rss=", "-p", str(server.pid)], capture_output=True, text=True).stdout
            intact = len(json.loads(Path(home, "library.json").read_text())["videos"]) == VIDEOS
        finally:
            server.kill()
            server.wait()
    good = sorted(t for _, ok, t, _ in results if ok)
    pick = lambda q: f"{good[min(len(good) - 1, int(q * len(good)))]:.2f}s" if good else "-"
    when = f"over {over}s" if over else "at once"
    print(f"{users:>6} users {when:<9}| {len(results):>6} requests | failed {100 * (1 - len(good) / len(results)):5.1f}% | "
          f"median {pick(.5)} | 95% {pick(.95)} | worst {pick(1)} | all done in {wall:.1f}s | "
          f"memory {int(peak or 0) // 1024} MB | server alive {alive} | library intact {intact}", flush=True)
    reasons = Counter(why for *_, why in results if why)
    if reasons:
        print("       failures:", dict(reasons), flush=True)


if __name__ == "__main__":
    raise_file_limit()
    if sys.argv[1:]:
        measure(*map(int, sys.argv[1:3]))  # users [seconds to spread them over]
    else:
        for users, over in ((100, 0), (1000, 0), (10000, 0), (10000, 60)):
            measure(users, over)
            time.sleep(20 if users >= 1000 else 0)  # let the machine free its ports
