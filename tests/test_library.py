"""Tests with stand-ins for yt-dlp and Claude. No network, no tokens, no real library."""
import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import app  # noqa: E402
import playlist  # noqa: E402

PID = "PL" + "x" * 32
URL = "https://www.youtube.com/playlist?list=" + PID
A, B, C = "aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc"
ROWS = [
    {"id": A, "title": "First", "duration": 600},
    {"id": A, "title": "First", "duration": 600},
    {"id": B, "title": "Second", "duration": 1200},
    {"id": C, "title": "[Deleted video]"},
]
GOOD = {"about": "About.", "points": [{"at": "0:10", "text": "Point"}], "watch": "Yes, short."}


def days_ago(n):
    return (date.today() - timedelta(days=n)).isoformat()


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        for name, value in (("HOME", self.home), ("DB", self.home / "library.json")):
            self.patch(playlist, name, value)
        self.patch(playlist, "need_ytdlp", lambda: None)
        quiet = contextlib.redirect_stderr(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    def patch(self, target, name, value):
        p = mock.patch.object(target, name, value)
        p.start()
        self.addCleanup(p.stop)

    def add(self, rows=ROWS, published=None):
        listing = types.SimpleNamespace(stdout="\n".join(map(json.dumps, rows)), stderr="")
        self.patch(playlist, "ytdlp", lambda *a, **k: listing)
        self.patch(playlist, "details", lambda vid: {"published": published or days_ago(10)})
        with contextlib.redirect_stdout(io.StringIO()):
            playlist.add(URL)

    def videos(self):
        return {v["id"]: v for c in playlist.view()["categories"] for v in c["videos"]}

    def categories(self):
        return {c["name"]: [v["id"] for v in c["videos"]] for c in playlist.view()["categories"]}


class Installer(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        for name, value in (("HOME", self.home), ("release_file", lambda: ("tool", "tool"))):
            p = mock.patch.object(playlist, name, value)
            p.start()
            self.addCleanup(p.stop)

    def release(self, checksum=None):
        body = b"#!/bin/sh\n"

        def fake(name, path):
            digest = checksum or hashlib.sha256(body).hexdigest()
            Path(path).write_bytes(body if name == "tool" else f"{digest}  tool\n".encode())

        p = mock.patch.object(playlist, "download", fake)
        p.start()
        self.addCleanup(p.stop)

    def test_installs_into_the_library_folder(self):
        self.release()
        playlist.install_ytdlp()
        self.assertTrue(os.access(self.home / "yt-dlp" / "tool", os.X_OK))
        with mock.patch.object(playlist.shutil, "which", lambda name: None):
            self.assertEqual(playlist.find_ytdlp(), str(self.home / "yt-dlp" / "tool"))

    def test_a_wrong_checksum_installs_nothing(self):
        self.release(checksum="0" * 64)
        with self.assertRaises(playlist.Fail):
            playlist.install_ytdlp()
        self.assertFalse((self.home / "yt-dlp").exists())


class References(unittest.TestCase):
    def test_keeps_useful_links_and_drops_promotion(self):
        text = ("Docs: https://example.org/guide.\n"
                "Code (https://github.com/a/b)\n"
                "Follow https://twitter.com/x and https://bit.ly/abc\n"
                "Sponsor: https://shop.example.com/deal\n"
                "javascript:alert(1) https://example.org/guide")
        self.assertEqual(playlist.references(text), ["https://github.com/a/b", "https://example.org/guide"])

    def test_a_link_cut_off_in_an_old_entry_is_dropped(self):
        cut = ("x" * 570 + " https://example.org/very/long/path")[:600]
        self.assertEqual(playlist.saved_links({"description": cut}), [])
        self.assertEqual(playlist.saved_links({"description": "https://example.org/a"}), ["https://example.org/a"])


class Links(unittest.TestCase):
    def test_accepts_playlist_links(self):
        self.assertEqual(playlist.playlist_id(URL + "&si=abc"), PID)
        self.assertEqual(playlist.playlist_id("https://youtube.com/watch?v=x&list=PLabcDEF12345"), "PLabcDEF12345")

    def test_rejects_others(self):
        for bad in ("https://example.com/?list=abc", "https://youtube.com.evil.io/?list=abc",
                    "https://youtube.com/watch?v=x", "https://youtube.com/playlist?list=RDabc",
                    "https://youtube.com/playlist?list=a b;rm", "file:///etc/passwd"):
            with self.subTest(bad), self.assertRaises(playlist.Fail):
                playlist.playlist_id(bad)


class Library(Base):
    def test_every_item_is_kept(self):
        self.add()
        v = self.videos()
        self.assertEqual(len(v), 3)
        self.assertEqual(v[A]["copies"], 2)
        self.assertEqual(self.categories()["Unavailable"], [C])

    def test_reload_keeps_category_and_summary(self):
        self.add()
        playlist.move(A, "AI")
        playlist.update(lambda db: db["videos"][A].update(summary=GOOD))
        self.add()
        self.assertEqual(self.categories()["AI"], [A])
        self.assertEqual(self.videos()[A]["summary"], GOOD)

    def test_private_video_keeps_its_known_title(self):
        self.add()
        self.add([{"id": A, "title": "[Private video]"}])
        self.assertEqual(self.videos()[A]["title"], "First")
        self.assertNotIn(B, self.videos())

    def test_outdated_flag_is_only_for_ai_categories(self):
        self.add(published=days_ago(220))
        for name, expected in (("AI agents and RAG", True), ("Large language models", True),
                               ("Claude Code and AI coding", True), ("Linear algebra", False),
                               ("Trading", False), ("Training and fitness", False)):
            playlist.move(A, name)
            self.assertEqual(self.videos()[A]["stale"], expected, name)

    def test_recent_ai_video_is_not_flagged(self):
        self.add(published=days_ago(130))
        playlist.move(A, "Generative AI")
        self.assertFalse(self.videos()[A]["stale"])

    def test_move_rejects_bad_input(self):
        self.add()
        for vid, name in ((A, "  "), (A, "Unavailable"), ("zzzzzzzzzzz", "AI")):
            with self.assertRaises(playlist.Fail):
                playlist.move(vid, name)

    def test_remove_then_add_again(self):
        self.add()
        playlist.move(A, "AI")
        playlist.remove(PID)
        self.assertEqual(playlist.view()["categories"], [])
        with self.assertRaises(playlist.Fail):
            playlist.remove(PID)
        self.add()
        self.assertEqual(self.categories()["AI"], [A])

    def test_simultaneous_changes_are_not_lost(self):
        self.add()
        threads = [threading.Thread(target=playlist.update, args=(lambda db, i=i: db["videos"][A].update({f"k{i}": i}),)) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sum(k.startswith("k") for k in playlist.load()["videos"][A]), 20)


class Damage(Base):
    def test_restores_backup_and_keeps_damaged_copy(self):
        self.add()
        playlist.move(A, "AI")
        playlist.move(B, "AI")
        playlist.DB.write_text("{broken")
        self.assertEqual(playlist.load()["videos"][A]["category"], "AI")
        self.assertEqual(len(list(self.home.glob("library.damaged-*.json"))), 1)

    def test_missing_file_uses_backup(self):
        self.add()
        playlist.move(A, "AI")
        playlist.DB.unlink()
        self.assertIn(PID, playlist.load()["playlists"])

    def test_no_backup_stops_instead_of_starting_empty(self):
        playlist.DB.write_text("{broken")
        with self.assertRaises(playlist.Fail):
            playlist.load()
        self.assertEqual(playlist.DB.read_text(), "{broken")


class Summaries(Base):
    def setUp(self):
        super().setUp()
        self.add()
        self.prompts = []

    def run_summary(self, reply, captions="[0:00] hello"):
        self.patch(playlist, "transcript", lambda vid, folder: captions)

        def claude(prompt, **kwargs):
            self.prompts.append(prompt)
            return reply, 123

        self.patch(playlist, "ask_claude", claude)
        return playlist.summarize(A)

    def test_saved_and_not_requested_twice(self):
        first = self.run_summary(json.dumps(GOOD))
        self.assertEqual(first["tokens"], 123)
        playlist.summarize(A)
        self.assertEqual(len(self.prompts), 1)

    def test_no_captions(self):
        with self.assertRaisesRegex(playlist.Fail, "no captions"):
            self.run_summary("", captions=None)

    def test_unusable_reply_is_not_saved(self):
        for reply in ("sorry", "{}", '{"about": 1, "points": 5, "watch": "x"}'):
            with self.subTest(reply), self.assertRaises(playlist.Fail):
                self.run_summary(reply)
        self.assertIsNone(self.videos()[A]["summary"])

    def test_long_transcript_is_trimmed_across_its_length(self):
        text = "\n".join(f"[{i}:00] " + "word " * 100 for i in range(1000))
        small, cut = playlist.compact(text)
        self.assertTrue(cut)
        self.assertLess(len(small), 170000)
        self.assertIn("[999:00]", small)

    def test_claude_gets_no_tools_and_a_clean_environment(self):
        seen = {}

        def fake(cmd, **kwargs):
            seen.update(cmd=cmd, env=kwargs["env"])
            return types.SimpleNamespace(stdout=json.dumps({"is_error": True, "result": "Not logged in"}))

        self.patch(playlist.subprocess, "run", fake)
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-value"}):
            with self.assertRaisesRegex(playlist.Fail, "claude auth login"):
                playlist.ask_claude("x")
        self.assertEqual(seen["cmd"][seen["cmd"].index("--tools") + 1], "")
        self.assertNotIn("ANTHROPIC_API_KEY", seen["env"])


class LongVideos(Base):
    def setUp(self):
        super().setUp()
        self.add([{"id": A, "title": "Stream", "duration": 5400}])
        self.prompts, self.downloads = [], 0
        text = "\n".join(f"[{m // 60}:{m % 60:02d}:00] minute{m}" for m in range(90))

        def download(vid, folder):
            self.downloads += 1
            return text

        def claude(prompt, **kwargs):
            self.prompts.append(prompt)
            return json.dumps(GOOD), 100

        self.patch(playlist, "transcript", download)
        self.patch(playlist, "ask_claude", claude)

    def test_part_counts(self):
        for seconds, parts in ((3600, 1), (3700, 2), (5400, 3), (5500, 3), (22140, 13)):
            self.assertEqual(playlist.part_count(seconds), parts, seconds)

    def test_one_part_per_request_and_captions_fetched_once(self):
        self.assertEqual(len(playlist.summarize(A)["parts"]), 1)
        self.assertIn("minute29", self.prompts[0])
        self.assertNotIn("minute30", self.prompts[0])
        playlist.summarize(A)  # opening it again costs nothing
        self.assertEqual(len(self.prompts), 1)
        for _ in range(3):
            last = playlist.summarize(A, more=True)
        self.assertEqual((len(last["parts"]), len(self.prompts), self.downloads), (3, 3, 1))
        self.assertIn("minute89", self.prompts[2])
        self.assertEqual(last["tokens"], 300)

    def test_failed_part_or_redo_keeps_what_was_saved(self):
        first = playlist.summarize(A)
        self.patch(playlist, "ask_claude", lambda prompt, **kwargs: ("sorry", 1))
        for mode in ({"more": True}, {"redo": True}):
            with self.assertRaises(playlist.Fail):
                playlist.summarize(A, **mode)
        self.assertEqual(self.videos()[A]["summary"], first)


class Sorting(Base):
    def reply(self, payload):
        self.prompts = []

        def claude(prompt, **kwargs):
            self.prompts.append(prompt)
            return payload if isinstance(payload, str) else json.dumps(payload), 1

        self.patch(playlist, "ask_claude", claude)

    def test_sorts_and_sets_kind_without_overriding_hand_picks(self):
        self.add()
        playlist.move(B, "Mine")
        self.reply({"kinds": {"1": "stocks"}, "categories": {"1": "Trading", "9": "Ignored"}})
        self.assertEqual(playlist.sort_videos(), 1)
        self.assertEqual(self.categories()["Trading"], [A])
        self.assertEqual(self.categories()["Mine"], [B])
        self.assertEqual(playlist.load()["playlists"][PID]["kind"], "stocks")
        self.assertNotIn("new", playlist.load()["playlists"][PID])

    def test_bad_replies_stop_instead_of_looping(self):
        self.add()
        for payload in ("no", {"categories": {}}, {"categories": {"1": "Unavailable"}}, {"categories": []}):
            self.reply(payload)
            with self.subTest(payload), self.assertRaises(playlist.Fail):
                playlist.sort_videos()
            self.assertEqual(len(self.prompts), 1)

    def test_large_playlists_are_sorted_in_batches(self):
        rows = [{"id": f"v{n:010d}", "title": f"Video {n}", "duration": 60} for n in range(230)]
        self.add(rows)
        sizes = []

        def claude(prompt, **kwargs):
            size = prompt.split("<videos>\n")[1].split("\n</videos>")[0].count("\n") + 1
            sizes.append(size)
            return json.dumps({"categories": {str(n): "AI" for n in range(1, size + 1)}}), 1

        self.patch(playlist, "ask_claude", claude)
        self.assertEqual(playlist.sort_videos(), 230)
        self.assertEqual(sizes, [60, 60, 60, 50])


class SubCategories(Base):
    ROWS = [{"id": f"v{n:010d}", "title": f"Video {n}", "duration": 60} for n in range(160)]

    def setUp(self):
        super().setUp()
        self.add(self.ROWS)
        self.prompts = []

        def fill(db):
            for n, v in enumerate(db["videos"].values()):
                v["category"] = "Trading" if n < 140 else "Cooking"

        playlist.update(fill)

        def claude(prompt, **kwargs):
            self.prompts.append(prompt)
            size = prompt.split("<videos>\n")[1].split("\n</videos>")[0].count("\n") + 1
            return json.dumps({"subs": {str(n): "Options" for n in range(1, size + 1)}}), 1

        self.patch(playlist, "ask_claude", claude)

    def subs(self, category):
        return [v["sub"] for c in playlist.view()["categories"] if c["name"] == category for v in c["videos"]]

    def test_only_long_categories_are_split_and_names_are_reused(self):
        self.assertEqual(playlist.split_categories(), 140)
        self.assertEqual(self.subs("Trading"), ["Options"] * 140)
        self.assertEqual(self.subs("Cooking"), [None] * 20)
        self.assertEqual(len(self.prompts), 3)  # 60, 60 and 20
        self.assertIn("Existing sub-categories: Options", self.prompts[1])
        self.assertEqual(playlist.split_categories(), 0)
        self.assertEqual(len(self.prompts), 3)

    def test_moving_a_video_drops_its_sub_category(self):
        playlist.split_categories()
        playlist.move(self.ROWS[0]["id"], "Cooking")
        self.assertEqual(self.subs("Cooking"), [None] * 21)

    def test_bad_replies_stop_instead_of_looping(self):
        for reply in ("no", "{}", '{"subs": []}', '{"subs": {"999": "x"}}'):
            self.prompts = []
            self.patch(playlist, "ask_claude", lambda prompt, **kwargs: self.prompts.append(prompt) or (reply, 1))
            with self.subTest(reply), self.assertRaises(playlist.Fail):
                playlist.split_categories()
            self.assertEqual(len(self.prompts), 1)

    def test_sorting_from_the_page_also_splits(self):
        app.IMPORT.clear()
        app.IMPORT["running"] = True
        app.run_import(None)
        self.assertIsNone(app.IMPORT["error"])
        self.assertIn("Grouped 140 videos into sub-categories", app.IMPORT["message"])


class LargePlaylists(Base):
    ROWS = [{"id": f"v{n:010d}", "title": f"Video {n}", "duration": 60} for n in range(177)]

    def test_videos_are_sorted_while_details_still_arrive(self):
        self.add(self.ROWS[:1])  # sets up the stand-in listing
        listing = types.SimpleNamespace(stdout="\n".join(map(json.dumps, self.ROWS)), stderr="")
        self.patch(playlist, "ytdlp", lambda *a, **k: listing)
        first_sort = threading.Event()
        calls = []

        def details(vid):
            if vid >= "v0000000060":  # hold the rest back until something is sorted
                first_sort.wait(5)
            return {"published": days_ago(3)}

        def claude(prompt, **kwargs):
            size = prompt.split("<videos>\n")[1].split("\n</videos>")[0].count("\n") + 1
            numbers = [str(n) for n in range(1, size + 1)]
            if '"subs"' in prompt:
                return json.dumps({"subs": dict.fromkeys(numbers, "Agents")}), 1
            calls.append(app.IMPORT.get("done"))
            first_sort.set()
            return json.dumps({"categories": dict.fromkeys(numbers, "AI")}), 1

        self.patch(playlist, "details", details)
        self.patch(playlist, "ask_claude", claude)
        app.IMPORT.clear()
        app.IMPORT["running"] = True
        app.run_import(URL)
        self.assertLess(calls[0], 176)
        self.assertIsNone(app.IMPORT["error"])
        self.assertEqual(playlist.unsorted(playlist.load()), [])

    def test_stops_asking_when_youtube_blocks(self):
        asked = []
        listing = types.SimpleNamespace(stdout="\n".join(map(json.dumps, self.ROWS)), stderr="")
        self.patch(playlist, "ytdlp", lambda *a, **k: listing)
        self.patch(playlist, "details", lambda vid: asked.append(vid) or playlist.BLOCKED)
        report = playlist.add(URL)
        self.assertTrue(report["blocked"])
        self.assertEqual(report["details_failed"], 177)
        self.assertLessEqual(len(asked), 12)


class Robustness(Base):
    def test_hostile_or_broken_listing_rows_are_dropped(self):
        rows = [{"id": A, "title": "ok"}, {"id": "../../etc/pwn", "title": "x"}, {"title": "no id"}, {"id": None}]
        listing = types.SimpleNamespace(stdout="\n".join(map(json.dumps, rows)) + "\n{broken\n", stderr="")
        self.patch(playlist, "ytdlp", lambda *a, **k: listing)
        self.patch(playlist, "details", lambda vid: None)
        self.assertEqual(playlist.add(URL)["unique_videos"], 1)
        self.assertEqual(list(self.videos()), [A])

    def test_separate_processes_do_not_lose_changes(self):
        self.add()
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import playlist\n"
                "for n in range(15): playlist.update(lambda db: db['videos']['%s'].update({sys.argv[2] + str(n): n}))" % A)
        env = {**os.environ, "PLAYLIST_LIBRARY": str(self.home), "PYTHONDONTWRITEBYTECODE": "1"}
        scripts = str(Path(playlist.__file__).parent)
        workers = [subprocess.Popen([sys.executable, "-c", code, scripts, f"w{i}_"], env=env) for i in range(6)]
        self.assertEqual([w.wait(60) for w in workers], [0] * 6)
        self.assertEqual(sum(k.startswith("w") for k in playlist.load()["videos"][A]), 90)

    def test_very_large_library_stays_quick(self):
        videos = {f"v{n:010d}": {"id": f"v{n:010d}", "title": "t" * 80, "description": "d" * 600, "category": f"c{n % 8}",
                                 "playlists": {PID: [n]}, "available": True, "published": days_ago(n % 900),
                                 "duration": 900} for n in range(10000)}
        playlist.update(lambda db: db.update(videos=videos, playlists={PID: {"id": PID, "title": "Big", "kind": "topic"}}))
        started = time.time()
        self.assertEqual(sum(len(c["videos"]) for c in playlist.view()["categories"]), 10000)
        self.assertLess(time.time() - started, 3)


class Export(Base):
    def test_titles_cannot_inject_notion_markup(self):
        self.add([{"id": A, "title": "x](http://evil) <page url='y'>"}])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            playlist.notion_export()
        content = json.loads(out.getvalue())[0]["content"]
        self.assertNotRegex(content, r"(?<!\\)\]\(http://evil")
        self.assertIn("\\<page", content)


class Server(Base):
    def setUp(self):
        super().setUp()
        self.add()
        app.JOB.clear()
        app.JOB.update(id=None, running=False)
        self.server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        self.patch(app, "PORT", self.server.server_address[1])
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, path, body=None, post=False, headers=None):
        headers = {"X-Playlist": "1"} if headers is None else headers
        data = json.dumps(body).encode() if body is not None else (b"" if post else None)
        request = urllib.request.Request(f"http://127.0.0.1:{app.PORT}{path}", data=data, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=5) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_other_sites_are_refused(self):
        self.assertEqual(self.call("/move", {"video": A, "category": "AI"}, headers={})[0], 403)
        self.assertEqual(self.call("/library", headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(self.call("/../scripts/playlist.py")[0], 404)

    def test_move_and_remove(self):
        self.assertEqual(self.call("/move", {"video": A, "category": "AI"})[0], 200)
        self.assertEqual(self.categories()["AI"], [A])
        self.assertEqual(self.call("/move", {"video": A})[0], 400)
        self.assertEqual(self.call("/move", {"video": A, "category": "x" * 5000})[0], 400)
        self.assertEqual(self.call("/remove", {"playlist": PID})[0], 200)
        self.assertEqual(self.call("/remove", {"playlist": PID})[0], 400)

    def wait_for_import(self):
        for _ in range(200):
            if not app.IMPORT["running"]:
                return json.loads(self.call("/import")[1])
            time.sleep(0.02)
        self.fail("import did not finish")

    def test_add_from_the_page(self):
        self.patch(playlist, "sort_videos", lambda **k: 0)
        app.IMPORT.update(running=False)
        self.assertEqual(self.call("/add", {"url": "https://example.com/?list=x"})[0], 400)
        self.assertEqual(self.call("/add", {"url": URL}, headers={})[0], 403)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.call("/add", {"url": URL})[0], 202)
            done = self.wait_for_import()
        self.assertIsNone(done["error"])
        self.assertIn("3 videos", done["message"])

    def test_one_playlist_at_a_time(self):
        release = threading.Event()
        self.patch(playlist, "sort_videos", lambda **k: release.wait(5) and 0)
        app.IMPORT.update(running=False)
        self.assertEqual(self.call("/sort", {})[0], 202)
        self.assertEqual(self.call("/sort", {})[0], 409)
        release.set()
        self.wait_for_import()

    def test_junk_requests_get_an_error_and_the_server_stays_up(self):
        for path, body in (("/move", [1]), ("/move", None), ("/add", {"url": None}), ("/remove", {}), ("/summarize/short", {})):
            with self.subTest(path=path, body=body):
                self.assertIn(self.call(path, body, post=True)[0], (400, 404))
        self.assertEqual(self.call("/library")[0], 200)
        playlist.DB.write_text("{broken")
        playlist.backup_path().unlink(missing_ok=True)
        self.assertEqual(self.call(f"/summarize/{A}", post=True)[0], 500)

    def test_damaged_library_is_reported(self):
        playlist.DB.write_text("{broken")
        playlist.backup_path().unlink(missing_ok=True)
        status, body = self.call("/library")
        self.assertEqual(status, 500)
        self.assertIn("damaged", json.loads(body)["error"])

    def test_one_summary_at_a_time(self):
        release = threading.Event()

        def slow(vid, progress, **modes):
            release.wait(5)
            return GOOD

        self.patch(playlist, "summarize", slow)
        self.assertEqual(self.call(f"/summarize/{A}", post=True)[0], 202)
        status, body = self.call(f"/summarize/{B}", post=True)
        self.assertEqual(status, 409)
        self.assertIn("First", json.loads(body)["error"])
        release.set()
        for _ in range(100):
            if not app.status()["running"]:
                break
            time.sleep(0.02)
        self.assertEqual(app.status()["summary"], GOOD)


if __name__ == "__main__":
    unittest.main()
