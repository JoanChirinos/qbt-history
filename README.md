# qbt-history

Keeps a history of your qBittorrent data for ezpz visualization.

qBittorrent only knows each torrent's totals right now. This reads them every 2 seconds, keeps
everything in a small database on your computer, and charts it at <http://127.0.0.1:8787>
([or another port](#changing-the-port)).

![The live view](docs/live.png)

## What you get

- **Live view:** the last 30 minutes, updating every 2 seconds.
- **History:** 6 hours to forever, or any start and end you pick. Drag across a chart to zoom in.
- **Your choice of detail,** from single 2-second readings to weekly totals.
- **Seven charts:** upload, download, ratio, ratio gained, total upload, downloaders and seeders.
- **Compare torrents,** and filter by size or category.
- **Insights:** leaderboards, when uploads happen, torrents nobody wants, and ratio milestones.
- **Daily backups** that check nothing went missing before they delete an old one.
- **Deleted torrents keep their history.**

It only reads from qBittorrent. It never adds, changes or removes a torrent. Nothing leaves your
computer, and the page can only be opened from the computer it runs on.

| History | Insights, in the dark theme |
|---|---|
| ![30 days of history](docs/history.png) | ![The Insights page](docs/insights-dark.png) |

## Try it without qBittorrent

```
python demo.py
```

This makes up some torrents and shows them at <http://127.0.0.1:8788>.

## Set it up

You need [Python](https://www.python.org/downloads/) 3.10 or newer. There is nothing else to install.
On Windows, type `py` instead of `python`.

1. In qBittorrent, open **Tools > Options > Web UI** and turn on the Web UI. Set the IP address to
   `127.0.0.1` and tick **Bypass authentication for clients on localhost**.
2. Download this repository, then run this in its folder:

   ```
   python qbt_history.py --restart
   ```

3. Open <http://127.0.0.1:8787>.

The first reading is only a starting point, so the charts fill in from there.

**On Windows,** `py qbt_history.py --install-startup` also starts it every time you log on. macOS and
Linux don't have this yet.

If you'd rather keep the login on, set `QBT_API_KEY` (qBittorrent 5.2 and newer), or `QBT_USER` and
`QBT_PASS`, as environment variables.

## Commands

| Command | What it does |
|---|---|
| `python qbt_history.py` | Run in this window |
| `--restart` | Stop the running copy, then start it hidden |
| `--stop` | Save everything and stop |
| `--install-startup` | Start hidden now, and at every logon (Windows) |
| `--backup-to FOLDER` | Choose where daily backups go, such as a cloud drive folder |
| `--backup` | Make a backup now |
| `--restore [FILE]` | Bring back the newest backup, or the one you name |
| `--backup-accept` | History was removed on purpose, so carry on from here |
| `--url`, `--port`, `--db` | Change qBittorrent's address, the page's port, or where the database is |

### Changing the port

The page uses port 8787 unless you set the `QBT_HISTORY_PORT` environment variable or add
`--port 9000` to the command. `--port` wins if you use both. After changing it, run
`--install-startup` again if you use that, because it remembers the port it was set up with.

## Where your data is

| System | Folder |
|---|---|
| Windows | `%LOCALAPPDATA%\qbt-history` |
| macOS | `~/Library/Application Support/qbt-history` |
| Linux | `~/.local/share/qbt-history` |

It's an ordinary SQLite database, so you can also query it yourself. It includes your torrents' names,
and so do its backups. Expect roughly 50 MB a year for each torrent that uploads around the clock.

## Good to know

- Seeder and downloader counts are whatever the tracker reports, which can be far off.
- Ratio here is uploaded ÷ the torrent's size, so 1 means one full copy. qBittorrent divides by what
  you downloaded, so the two can differ slightly.
- Torrents you deleted before you started using this can't be recovered.

## Working on it

```
python -m pip install pytest
python -m pytest
```

The browser tests are skipped unless you also install Playwright
(`python -m pip install playwright`, then `python -m playwright install chromium`).

If you change how the page looks, `python docs/screenshots.py` retakes the pictures above. It needs
Playwright too.

## License

[GPL-3.0](LICENSE)
