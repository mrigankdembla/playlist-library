#!/usr/bin/env python3
"""Local web app for the playlist library. Listens on this Mac only."""
import errno
import json
import os
import re
import shutil
import sys
import threading
import time
import urllib.request
import webbrowser
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import playlist

PORT = int(os.environ.get("PLAYLIST_PORT", "8765"))
PAGE = Path(__file__).resolve().parent.parent / "assets" / "index.html"


# Only one summary runs at a time.
JOB = {"id": None, "running": False}
JOB_LOCK = threading.Lock()


def run_job(vid, mode):
    def progress(stage):
        JOB.update(stage=stage, stage_started=time.time())

    try:
        result, error = playlist.summarize(vid, progress, more=mode == "next", redo=mode == "redo"), None
    except playlist.Fail as e:
        result, error = None, str(e)
    except Exception as e:
        print(repr(e), file=sys.stderr)
        result, error = None, "Something went wrong. See the app's terminal."
    with JOB_LOCK:
        JOB.update(running=False, summary=result, error=error)


# Adding and sorting playlists: one at a time, alongside summaries.
IMPORT = {"running": False}


FIRST_BATCH = 24  # sort this many as soon as their details are in


def run_import(url):
    """Read a playlist and sort it at the same time, so videos appear category by category."""
    report, message, error, sort_error = None, None, None, None
    sorted_now = 0

    def sort(only=None):
        nonlocal sorted_now, sort_error
        IMPORT["sorting"] = True
        try:
            sorted_now += playlist.sort_videos(only=only)
            IMPORT["sorted"] = sorted_now
        except playlist.Fail as e:
            sort_error = str(e)
        finally:
            IMPORT["sorting"] = False

    try:
        if url:
            result = {}

            def fetch():
                try:
                    result["report"] = playlist.add(url, progress=lambda stage, done=0, total=0: IMPORT.update(stage=stage, done=done, total=total))
                except BaseException as e:
                    result["error"] = e

            adding = threading.Thread(target=fetch, daemon=True)
            adding.start()
            while adding.is_alive():
                ready = [v["id"] for v in playlist.unsorted(playlist.load()) if v.get("published")]
                if len(ready) >= FIRST_BATCH and not sort_error:
                    sort(set(ready))
                else:
                    adding.join(0.5)
            if "error" in result:
                raise result["error"]
            report = result["report"]
        IMPORT["stage"] = "sorting"
        sort_error = None  # one more try for whatever is left
        sort()
        split, split_error = 0, None
        if not sort_error:
            IMPORT["stage"] = "splitting"
            try:
                split = playlist.split_categories()
            except playlist.Fail as e:
                split_error = str(e)
        message = (f"Added “{report['title']}”: {report['unique_videos']} videos, {report['hours']} hours."
                   if report else f"Sorted {sorted_now} videos." if sorted_now or not split
                   else f"Grouped {split} videos into sub-categories.")
        if report and report.get("blocked"):
            message += (f" YouTube started blocking requests, so {report['details_failed']} dates are missing."
                        " Add the link again in an hour or so; only those are fetched.")
        elif report and report["details_failed"]:
            message += f" {report['details_failed']} dates could not be read; add the link again to retry."
        if sort_error:
            error = f"Could not sort every video. {sort_error}"
        elif split_error:
            error = f"Could not split the long categories. {split_error}"
    except playlist.Fail as e:
        error = str(e)
    except Exception as e:
        print(repr(e), file=sys.stderr)
        error = "Something went wrong. See the app's terminal."
    with JOB_LOCK:
        IMPORT.update(running=False, message=message, error=error)


def start_import(url):
    with JOB_LOCK:
        if IMPORT["running"]:
            return False
        IMPORT.clear()
        IMPORT.update(running=True, stage="listing" if url else "sorting", done=0, total=0, sorted=0,
                      playlist=playlist.playlist_id(url) if url else None)
    threading.Thread(target=run_import, args=(url,), daemon=True).start()
    return True


def status():
    now = time.time()
    with JOB_LOCK:
        out = dict(JOB)
    if out["running"]:
        out["elapsed"] = int(now - out["started"])
        out["stage_elapsed"] = now - out["stage_started"]
    return out


# The library is read on every page load: keep the reply until the file (or the day) changes.
CACHE = {"key": None, "body": b""}
CACHE_LOCK = threading.Lock()


def library_body():
    try:
        st = playlist.DB.stat()
        key = (str(playlist.DB), st.st_mtime_ns, st.st_size, st.st_ino, date.today())
    except FileNotFoundError:
        key = None
    with CACHE_LOCK:
        if key is None or CACHE["key"] != key:
            CACHE.update(key=key, body=json.dumps(playlist.view()).encode())
        return CACHE["body"]


class Server(ThreadingHTTPServer):
    request_queue_size = 1024  # the default of 5 refuses connections that arrive together
    daemon_threads = True


class Handler(BaseHTTPRequestHandler):
    timeout = 30  # a client that stops mid-request does not hold a thread for ever

    def log_message(self, *args):
        pass  # the page polls every second


    def send(self, code, body, kind="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def local(self):
        # Stops other websites reaching this server through a rebound hostname.
        return self.headers.get("Host") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}")

    def do_GET(self):
        if not self.local():
            return self.send(403, {"error": "forbidden"})
        if self.path == "/":
            return self.send(200, PAGE.read_bytes(), "text/html")
        if self.path == "/library":
            try:
                return self.send(200, library_body())
            except playlist.Fail as e:
                return self.send(500, {"error": str(e)})
        if self.path == "/job":
            return self.send(200, status())
        if self.path == "/import":
            with JOB_LOCK:
                return self.send(200, dict(IMPORT))
        self.send(404, {"error": "not found"})

    def edit(self):
        try:
            size = int(self.headers.get("Content-Length") or 0)
            if not 0 < size <= 2000:
                raise ValueError
            data = json.loads(self.rfile.read(size))
            if self.path in ("/add", "/sort"):
                url = None
                if self.path == "/add":
                    url = str(data["url"]).strip()
                    playlist.playlist_id(url)  # reject bad links straight away
                if not start_import(url):
                    return self.send(409, {"error": "Wait for the current playlist to finish first."})
                return self.send(202, {"started": True})
            if self.path == "/move":
                playlist.move(str(data["video"]), str(data["category"]))
            else:
                playlist.remove(str(data["playlist"]))
        except playlist.Fail as e:
            return self.send(400, {"error": str(e)})
        except (ValueError, KeyError, TypeError):
            return self.send(400, {"error": "Bad request."})
        self.send(200, {"ok": True})

    def do_POST(self):
        # A custom header cannot be sent cross-site without permission we never give.
        if not self.local() or self.headers.get("X-Playlist") != "1":
            return self.send(403, {"error": "forbidden"})
        if self.path in ("/move", "/remove", "/add", "/sort"):
            return self.edit()
        m = re.fullmatch(r"/summarize/([A-Za-z0-9_-]{11})(?:/(next|redo))?", self.path)
        if not m:
            return self.send(404, {"error": "not found"})
        vid, mode = m.groups()
        try:
            video = playlist.load()["videos"].get(vid)
        except playlist.Fail as e:
            return self.send(500, {"error": str(e)})
        if not video:
            return self.send(404, {"error": "That video is not in the library."})
        saved = video.get("summary")
        unfinished = saved and len(saved.get("parts", [])) < saved.get("parts_total", 0)
        if saved and mode != "redo" and not (mode == "next" and unfinished):
            return self.send(200, {"summary": video["summary"]})
        with JOB_LOCK:
            if JOB["running"]:
                return self.send(409, {"error": f"Wait for “{JOB['title']}” to finish first.", "busy": JOB["id"]})
            minutes = min((video.get("duration") or 0) / 60, 30 if (video.get("duration") or 0) > playlist.LONG else 60)
            JOB.clear()
            JOB.update(id=vid, title=video["title"], running=True, stage="captions", started=time.time(),
                       stage_started=time.time(), estimate=round(min(240, 10 + minutes * 0.3)))
        threading.Thread(target=run_job, args=(vid, mode), daemon=True).start()
        self.send(202, {"started": True})


def already_running(address):
    try:
        with urllib.request.urlopen(address + "/job", timeout=2) as r:
            return "running" in json.load(r)
    except (OSError, ValueError):
        return False


def main(argv):
    """Start the app and open it in the browser. --no-open skips the browser."""
    address = f"http://127.0.0.1:{PORT}"
    show = "--no-open" not in argv
    if not shutil.which(os.environ.get("CLAUDE_BIN", "claude")):
        print("Warning: claude was not found. Fix:  install Claude Code, then: claude auth login", file=sys.stderr)
    if not playlist.find_ytdlp():
        print("yt-dlp will be downloaded the first time you add a playlist.", file=sys.stderr)
    try:
        server = Server(("127.0.0.1", PORT), Handler)
    except OSError as e:
        if e.errno != errno.EADDRINUSE:
            raise
        if not already_running(address):
            sys.exit(f"Port {PORT} is used by another program. Try:  PLAYLIST_PORT={PORT + 1} playlist-library")
        print(f"Already running: {address}")
        if show:
            webbrowser.open(address)
        return
    print(f"Playlist library: {address}  (Ctrl+C to stop)", flush=True)
    if show:
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        server.server_close()


if __name__ == "__main__":
    main(sys.argv[1:])
