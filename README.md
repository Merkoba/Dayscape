<div align="center">
  <img src="dayscape/assets/dayscape.svg" alt="Dayscape Logo" width="128" height="128">
  <h1>Dayscape</h1>
  <p>A fast, private, and visual daily vibe journal for your desktop.</p>
</div>

## Overview

**Dayscape** is a dark-themed desktop application (built with Python and PySide6/Qt) for logging how each day went and spotting patterns over time. Instead of long-form journaling, Dayscape is designed for quick daily entries: pick a score from **1 to 10** and jot down 3–5 short bullet points or `#tags`.

With color-coded year heatmaps, month and week calendars, trend charts, and an instant query language, you can see your good and rough stretches at a glance and compare weekdays, months, and years effortlessly.

## Screenshots

![](img/readme_1.png)

![](img/readme_2.png)

![](img/readme_3.png)

![](img/readme_4.png)

![](img/readme_5.png)

![](img/readme_6.png)

## Features

- **Frictionless Daily Entry**: Click any day, rate it from 1–10, and type quick bullets (`- ` auto-continues, no distracting spellcheck squiggles). Changes autosave seamlessly.
- **Year, Month & Week Views**:
  - **Year**: GitHub-style daily heatmap with weekly average pills, weekday averages, and monthly/yearly sparkline strips.
  - **Month**: Calendar grid showing note previews, daily score badges, and weekly averages.
  - **Week**: Side-by-side 7-day cards comparing each day against your usual average for that weekday.
- **Insights Dashboard**: Rolling short/long averages, weekday averages with `±1σ` swing whiskers, score distribution, recurring `#tag` & keyword impact, and peak/dip days across 30 days, 90 days, a specific year, or all time.
- **Instant Search (`Ctrl+K` / `Ctrl+F`)**: Accent- and case-insensitive search with filters for phrases, exclusions, tags, scores, weekdays, months, and years.
- **Private Local Storage**: All entries are stored locally in a single SQLite database (`WAL` mode) with an in-memory cache for instant view switching.
- **Optional Git Backup & Sync**: Configure a remote Git repository in the **Storage** tab to automatically commit and push changes in the background (5s debounce), or trigger manual multi-device sync with row-level conflict merging.
- **NixOS Ready**: Ships with `flake.nix` and `run_nix.sh` for reproducible runs and development on NixOS/Linux.

## Installation & Usage

### NixOS / Nix

Run directly from the repository using the helper script (launches via `nix develop` with your local working tree):

```bash
# Launch your journal
./run_nix.sh

# Try it out with a generated demo dataset (in-memory, does not touch your database)
./run_nix.sh --demo
```

Or build and run via Nix flakes:

```bash
# Launch your journal
nix run .

# Run with sample data
nix run . -- --demo
```

### Standard Python (non-Nix)

Requires Python 3.11+ and PySide6:

```bash
pip install .
dayscape          # or: python -m dayscape --demo
```

## Search Queries & Shortcuts

### Keyboard Shortcuts

| Shortcut | Action |
| --- | --- |
| `Ctrl+K` / `Ctrl+F` | Open Search |
| `Esc` | Release notes focus / close Search |
| `Alt+←` / `Alt+→` | Previous / next day |
| `Alt+↑` / `Alt+↓` | Previous / next week |

### Search Syntax

Plain words match anywhere in a day's notes (all words must match, accent- and case-insensitive). Combine them with any of these filters:

| Filter | Example | Meaning |
| --- | --- | --- |
| `"phrase"` | `"coffee in bed"` | Exact phrase |
| `-word` | `-rain` | Exclude days containing word/phrase |
| `#tag` | `#gym` | Days tagged `#gym` (prefix match) |
| `score:` / `s:` | `score:8`, `s:3-5` | Exact score or inclusive range (`3-5` / `3..5`) |
| Comparisons | `score>=8`, `>=8`, `<4` | Score comparisons (`=`, `>`, `<`, `>=`, `<=`) |
| `is:` | `is:rated`, `is:unrated` | Rated or unrated days |
| `day:` / `d:` | `day:mon`, `day:sat,sun`, `day:weekend` | Specific weekdays, `weekday`, or `weekend` |
| `month:` / `m:` | `month:mar`, `month:3,4` | Specific month(s) |
| `year:` / `y:` | `year:2026` | Specific year |

## Data Location & Git Sync

Your SQLite database (`dayscape.db`) is stored locally at:

- **Linux**: `${XDG_DATA_HOME:-~/.local/share}/dayscape/dayscape.db`
- **macOS**: `~/Library/Application Support/Dayscape/dayscape.db`
- **Windows**: `%LOCALAPPDATA%\Dayscape\dayscape.db`

You can open the database folder or configure a remote Git repository (e.g., a private GitHub repo over SSH) from the **Storage** tab. Dayscape checkpoints SQLite's WAL before committing and ignores temporary `-wal`/`-shm` sidecar files via `.gitignore`.

## Development

Enter the declarative dev shell (includes Python, PySide6, Qt Wayland/SVG plugins, `git`, `ruff`, and `pytest`):

```bash
nix develop
```

Inside the shell:

```bash
# Lint
ruff check dayscape/ tests/

# Run tests
QT_QPA_PLATFORM=offscreen pytest tests/

# Run from source
python -m dayscape --demo
```

## License

GPLv3 — see [LICENSE](LICENSE).
