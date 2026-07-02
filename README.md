# HUD Radar

A transparent, always-on-top **flight radar overlay** for Windows 11. It reads your
latitude/longitude from a config file, plots live aircraft around you (public ADS-B
data from the [OpenSky Network](https://opensky-network.org/)), and draws them on a
radar scope that floats on top of everything else on your screen.

![scope](docs/preview.png)

## Features

- Transparent, frameless, always-on-top HUD overlay.
- Configurable home position (lat/lon) and radar range (e.g. 100 km).
- Live aircraft blips with heading, callsign, altitude (flight level) and a
  side panel listing the closest contacts (distance / altitude / speed).
- Animated radar sweep, range rings, compass, and km/nm units.
- Click-through mode so the HUD doesn't block the apps underneath.
- Auto-refresh of live positions on a configurable interval.
- Optional auto-start at Windows sign-in.

## Quick start

1. Install [Python 3.10+](https://www.python.org/downloads/) (check "Add to PATH").
2. Edit **`config.yaml`** and set your `latitude` / `longitude` (and `radius_km`).
3. Double-click **`run.bat`**. On first launch it creates a virtual environment,
   installs dependencies, and starts the HUD.

That's it — the radar appears in the top-right corner.

### Manual run (optional)

```powershell
cd c:\dev\hud-radar
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python hud_radar.py
```

## Configuration

All settings live in [`config.yaml`](config.yaml). **Edit the file, then restart the
app** for changes to take effect.

| Key                            | Meaning                                                                           |
| ------------------------------ | --------------------------------------------------------------------------------- |
| `latitude` / `longitude`   | Your position in decimal degrees.                                                 |
| `radius_km`                  | Radar range. Aircraft beyond this are hidden.                                     |
| `refresh_seconds`            | **Data refresh interval** in seconds (>= 10 for anonymous OpenSky).         |
| `units`                      | `km` or `nm` for labels.                                                      |
| `data.source`                | Primary source:`opensky` or `adsblol`.                                        |
| `data.fallback`              | Source used when the primary fails (`null` to disable).                         |
| `data.cache_max_age_seconds` | Serve last data from disk when all sources fail, up to this age (`0` disables). |
| `window.size`                | Diameter of the scope in pixels.                                                  |
| `window.opacity`             | 0.0 (transparent) .. 1.0 (solid).                                                 |
| `window.always_on_top`       | Keep above other windows.                                                         |
| `window.click_through`       | Let clicks pass to windows underneath.                                            |
| `window.x` / `window.y`    | Screen position (null = auto top-right).                                          |
| `opensky.username/password`  | Optional OpenSky login for higher rate limits.                                    |

## Hotkeys

| Key             | Action                                         |
| --------------- | ---------------------------------------------- |
| `Esc` / `Q` | Quit                                           |
| `C`           | Toggle click-through (mouse passes underneath) |
| `L`           | Toggle the contacts list panel                 |
| `+` / `-`   | Zoom radar range in / out                      |
| drag            | Move the HUD (when not in click-through mode)  |

## Auto-start at sign-in

```powershell
powershell -ExecutionPolicy Bypass -File .\install-startup.ps1
```

This drops a shortcut into your Startup folder. Delete that shortcut to disable.

## Notes & limitations

- Flight data is public ADS-B. Two sources are supported and configurable:
  **OpenSky Network** (optional login for higher limits) and **adsb.lol**
  (community feed, free, no login). If the primary source is rate-limited or
  down, the app automatically tries the `data.fallback` source, and if both
  fail it keeps showing the last result from an on-disk cache
  (`.cache/flights.json`) until it goes stale. The scope shows the active
  source and cache age at the bottom-left.
- The data refresh interval is set by `refresh_seconds` in `config.yaml`.
- Coverage depends on ground receivers - very low-altitude or remote
  traffic may not appear.
- This tool is for **situational awareness only**. Not for navigation or any
  operational/air-traffic use.
