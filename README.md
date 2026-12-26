# playlist-library

[![tests](https://github.com/mrigankdembla/playlist-library/actions/workflows/tests.yml/badge.svg)](https://github.com/mrigankdembla/playlist-library/actions/workflows/tests.yml)
[![licence: MIT](https://img.shields.io/badge/licence-MIT-blue)](LICENSE)
![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-3776AB?logo=python&logoColor=white)
![macOS and Linux](https://img.shields.io/badge/platform-macOS%20%7C%20Linux-lightgrey?logo=apple)
![Claude Code skill](https://img.shields.io/badge/Claude%20Code-skill-D97757?logo=claude&logoColor=white)

Turn a pile of saved YouTube playlists into a library you can get through: videos sorted into
categories, publish dates up front, and a short summary when you ask for one.

A [Claude Code](https://claude.com/claude-code) skill with a small local web app. It also works on
its own from the terminal.

![The library: videos from two playlists sorted into categories](docs/library.png)

A summary appears only when you ask for one:

<img src="docs/summary.png" alt="A video summary with timestamps and a Watch it? verdict" width="620">

<sub>Demo library made from public 3Blue1Brown playlists. Thumbnails belong to their creator.</sub>

## What you get

- Paste a playlist link. Videos are sorted into categories as they load.
- Long categories are split into sub-categories you can filter by, such as Options or Swing trading.
- Switch between playlists without processing anything again.
- Summaries only when you click, with timestamps and a "Watch it?" verdict.
- Videos over an hour are summarised in 30-minute parts, one per click.
- Reference links from each description, such as GitHub repos.
- Copy a playlist as a workbook (category, video link, summary, links) into Notion or Google Docs.
- A "May be outdated" flag on AI videos older than six months.
- Watched marks, search, sorting, moving videos between categories.
- Optional export to Notion through Claude Code.

## Requirements

- macOS or Linux (Windows is not supported)
- Python 3.9 or newer (no Python packages needed)
- Claude Code, signed in (`claude auth login`). Sorting and summaries use your own account.

[yt-dlp](https://github.com/yt-dlp/yt-dlp) reads YouTube. If you have it, the app uses yours. If not, it
downloads the official release into `~/playlist_library/yt-dlp` the first time (about 40 MB, checked
against the published checksum) and refreshes that copy monthly.

## Install

```bash
git clone https://github.com/mrigankdembla/playlist-library ~/.claude/skills/playlist-library
```

```bash
mkdir -p ~/.local/bin && ln -s ~/.claude/skills/playlist-library/scripts/app.py ~/.local/bin/playlist-library
```

If your shell cannot find `playlist-library`, run `python3 ~/.claude/skills/playlist-library/scripts/app.py`.

Then run `playlist-library` (it opens http://127.0.0.1:8765), or in Claude Code type
`/playlist-library <playlist link>`.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `PLAYLIST_LIBRARY` | `~/playlist_library` | Where your data lives |
| `PLAYLIST_PORT` | `8765` | Port of the local app |
| `PLAYLIST_MODEL` | `haiku` | Model for sorting and summaries |
| `PLAYLIST_CLAUDE` | | `settings` uses the provider in `~/.claude/settings.json` |

## Privacy and safety

- Your library, captions and summaries stay on your computer. Video titles, descriptions and
  captions are sent to Claude for sorting and summarising.
- The app listens on 127.0.0.1 only and refuses requests from other websites.
- Claude runs with every tool switched off, so text inside a video cannot make it do anything.
- Browser cookies are read only if you pass `--browser` yourself.

## Tested

`python3 -m unittest discover -s tests` uses stand-ins: no network and no tokens.

The app is built for one person on their own computer. Summaries use your own Claude account and
its limits, one at a time. It has no logins, so do not put it on a public server.

## Known limits

- YouTube may block heavy use ("confirm you're not a bot"). The app stops asking; try again later.
- Videos without captions cannot be summarised.
- Private playlists need the command line: `python3 scripts/playlist.py add <link> --browser chrome`.
- Watched marks are stored in the browser, not in the library.

## Licence

MIT
