# playlist-library

Turn a pile of saved YouTube playlists into a library you can get through: videos sorted into
categories, publish dates up front, and a short summary when you ask for one.

A [Claude Code](https://claude.com/claude-code) skill with a small local web app. It also works on
its own from the terminal.

## What you get

- Paste a playlist link. Videos are sorted into categories as they load.
- Switch between playlists without processing anything again.
- Summaries only when you click, with timestamps and a "Watch it?" verdict.
- Videos over an hour are summarised in 30-minute parts, one per click.
- "May be outdated" flags: 6 months for general topics, 3 for stocks, never for music.
- Watched marks, search, sorting, moving videos between categories.
- Optional export to Notion through Claude Code.

## Requirements

- macOS or Linux (Windows is not supported)
- Python 3.9 or newer (no Python packages needed)
- [yt-dlp](https://github.com/yt-dlp/yt-dlp), kept up to date
- Claude Code, signed in (`claude auth login`). Sorting and summaries use your own account.

## Install

```bash
git clone https://github.com/mrigankdembla/playlist-library ~/.claude/skills/playlist-library
```

```bash
ln -s ~/.claude/skills/playlist-library/scripts/app.py ~/.local/bin/playlist-library
```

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

`python3 tools/loadtest.py` load tests the local server with 500 videos (Apple Silicon MacBook Air):

| Simulated users | Failed requests | 95th percentile |
|---|---|---|
| 100 at once | 0% | 0.02 s |
| 1,000 at once | 0% | 0.82 s |
| 10,000 over 60 s | 0% | under 0.01 s |
| 10,000 at once | most fail | - |

It is a one-person app: these figures cover page and library requests, not thousands of
simultaneous summaries. Model calls run one at a time, on one account. It has no logins, so do not
put it on a public server.

## Known limits

- YouTube may block heavy use ("confirm you're not a bot"). The app stops asking; try again later.
- Videos without captions cannot be summarised.
- Private playlists need the command line: `python3 scripts/playlist.py add <link> --browser chrome`.
- Watched marks are stored in the browser, not in the library.

## Licence

MIT
