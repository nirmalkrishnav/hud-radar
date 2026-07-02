"""HUD Radar - a transparent, always-on-top flight radar overlay for Windows 11.

Run:  python hud_radar.py
Config lives in config.yaml (edit + restart to apply).

Hotkeys:
    Esc / Q .... quit
    C .......... toggle click-through (mouse passes to windows below)
    L .......... toggle the aircraft list panel
    + / - ...... zoom radar range in / out
    drag ....... move the HUD (when not click-through)
"""
from __future__ import annotations

import math
import os
import sys
import time
from typing import List

from PySide6.QtCore import Qt, QThread, QTimer, Signal, QPointF
from PySide6.QtGui import (
    QColor,
    QFont,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QRadialGradient,
)
from PySide6.QtWidgets import QApplication, QWidget

from geo import Config, km_to_units, load_config, haversine_km, bearing_deg
from flight_client import Aircraft, FlightClient

CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.yaml")

# Palette (radar green HUD look)
COL_BG = QColor(2, 10, 6, 235)
COL_RING = QColor(40, 220, 120, 90)
COL_RING_TEXT = QColor(90, 255, 160, 160)
COL_GRID = QColor(30, 200, 110, 55)
COL_SWEEP = QColor(60, 255, 150, 130)
COL_PLANE = QColor(120, 255, 180)
COL_PLANE_CLOSE = QColor(255, 210, 90)
COL_TEXT = QColor(160, 255, 200)
COL_TEXT_DIM = QColor(110, 200, 150)
COL_ACCENT = QColor(80, 255, 170)

TRAIL_MAX = 14          # points kept per aircraft trail
TRAIL_TTL = 120.0       # drop a trail if the aircraft vanishes for this long

_color_cache: dict = {}


def color_for(key: str) -> QColor:
    """Stable bright color per aircraft so its trail is easy to follow."""
    c = _color_cache.get(key)
    if c is None:
        hue = (abs(hash(key)) % 360)
        c = QColor.fromHsv(hue, 205, 255)
        _color_cache[key] = c
    return c


def fmt_eta(hours):
    if hours is None:
        return "--"
    if hours < 1:
        return f"{int(hours * 60)}m"
    return f"{hours:.1f}h"


class FetchWorker(QThread):
    """Background thread that polls the flight API on an interval."""

    result = Signal(object)
    error = Signal(str)

    def __init__(self, client: FlightClient, cfg: Config):
        super().__init__()
        self.client = client
        self.cfg = cfg
        self._running = True

    def stop(self):
        self._running = False

    def run(self):
        while self._running:
            try:
                data = self.client.fetch(
                    self.cfg.latitude, self.cfg.longitude, self.cfg.radius_km
                )
                if self._running:
                    self.result.emit(data)
            except Exception as exc:  # network / parse errors surface to HUD
                if self._running:
                    self.error.emit(str(exc))
            # Sleep in small slices so stop() is responsive
            for _ in range(self.cfg.refresh_seconds * 10):
                if not self._running:
                    return
                self.msleep(100)


class RadarHud(QWidget):
    def __init__(self, cfg: Config):
        super().__init__()
        self.cfg = cfg
        self.aircraft: List[Aircraft] = []
        self.status = "connecting..."
        self.source = "--"
        self.from_cache = False
        self.last_update = 0.0
        self.sweep_angle = 0.0
        self.show_list = True
        self.range_km = cfg.radius_km

        self.trails: dict = {}  # icao24 -> {"pts": [(lat,lon)...], "t": ts}

        self._drag_pos = None

        self._init_window()

        # Flight data worker
        self.client = FlightClient(cfg)
        self.worker = FetchWorker(self.client, cfg)
        self.worker.result.connect(self._on_data)
        self.worker.error.connect(self._on_error)
        self.worker.start()

        # Animation timer (radar sweep + repaint)
        self.anim = QTimer(self)
        self.anim.timeout.connect(self._tick)
        self.anim.start(33)  # ~30 fps

    # ---------- window setup ----------
    def _init_window(self):
        flags = Qt.FramelessWindowHint | Qt.Tool
        if self.cfg.window.always_on_top:
            flags |= Qt.WindowStaysOnTopHint
        if self.cfg.window.click_through:
            flags |= Qt.WindowTransparentForInput
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowOpacity(self.cfg.window.opacity)
        self.setWindowTitle("HUD Radar")

        size = self.cfg.window.size
        panel_w = 300 if self.show_list else 0
        self.resize(size + panel_w, size)

        screen = QApplication.primaryScreen().availableGeometry()
        x = self.cfg.window.x
        y = self.cfg.window.y
        if x is None:
            x = screen.right() - self.width() - 24
        if y is None:
            y = screen.top() + 24
        self.move(int(x), int(y))

    # ---------- data callbacks ----------
    def _on_data(self, result):
        self.aircraft = result.aircraft
        self.source = result.source
        self.from_cache = result.from_cache
        if result.source == "none":
            self.status = "no data"
        elif result.from_cache:
            self.status = f"cached {result.age_seconds}s"
            self.last_update = time.time() - result.age_seconds
        else:
            self.status = "live"
            self.last_update = time.time()
        self._update_trails()

    def _update_trails(self):
        now = time.time()
        for ac in self.aircraft:
            if not ac.icao24 or ac.lat is None or ac.lon is None:
                continue
            entry = self.trails.setdefault(ac.icao24, {"pts": [], "t": now})
            pts = entry["pts"]
            if not pts or pts[-1] != (ac.lat, ac.lon):
                pts.append((ac.lat, ac.lon))
                if len(pts) > TRAIL_MAX:
                    del pts[0]
            entry["t"] = now
        for key in [k for k, v in self.trails.items() if now - v["t"] > TRAIL_TTL]:
            del self.trails[key]

    def _on_error(self, msg: str):
        self.status = f"error: {msg[:40]}"

    def _tick(self):
        self.sweep_angle = (self.sweep_angle + 2.0) % 360.0
        self.update()

    # ---------- interaction ----------
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event):
        if self._drag_pos is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)

    def mouseReleaseEvent(self, event):
        self._drag_pos = None

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key_Escape, Qt.Key_Q):
            self.close()
        elif key == Qt.Key_C:
            self._toggle_click_through()
        elif key == Qt.Key_L:
            self.show_list = not self.show_list
            self._init_window()
        elif key in (Qt.Key_Plus, Qt.Key_Equal):
            self.range_km = max(10.0, self.range_km * 0.8)
        elif key in (Qt.Key_Minus, Qt.Key_Underscore):
            self.range_km = min(self.cfg.radius_km, self.range_km / 0.8)

    def _toggle_click_through(self):
        self.cfg.window.click_through = not self.cfg.window.click_through
        # Reapply flags (window must be re-shown after flag change)
        self._init_window()
        self.show()

    def closeEvent(self, event):
        self.worker.stop()
        self.worker.wait(1500)
        event.accept()

    # ---------- painting ----------
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)

        size = self.cfg.window.size
        cx, cy = size / 2.0, size / 2.0
        radius = size / 2.0 - 28

        self._draw_scope_bg(p, cx, cy, radius)
        self._draw_rings(p, cx, cy, radius)
        self._draw_sweep(p, cx, cy, radius)
        self._draw_aircraft(p, cx, cy, radius)
        self._draw_hud_text(p, size)
        if self.show_list:
            self._draw_list(p, size)
        p.end()

    def _draw_scope_bg(self, p, cx, cy, radius):
        grad = QRadialGradient(cx, cy, radius)
        grad.setColorAt(0.0, QColor(6, 26, 16, 235))
        grad.setColorAt(1.0, COL_BG)
        p.setBrush(grad)
        p.setPen(QPen(COL_ACCENT, 2))
        p.drawEllipse(QPointF(cx, cy), radius, radius)

    def _draw_rings(self, p, cx, cy, radius):
        p.setPen(QPen(COL_RING, 1))
        rings = 4
        for i in range(1, rings + 1):
            r = radius * i / rings
            p.setPen(QPen(COL_RING, 1, Qt.DashLine if i < rings else Qt.SolidLine))
            p.drawEllipse(QPointF(cx, cy), r, r)
            # range label
            rng = km_to_units(self.range_km * i / rings, self.cfg.units)
            p.setPen(QPen(COL_RING_TEXT))
            p.setFont(QFont("Consolas", 8))
            p.drawText(int(cx + 4), int(cy - r + 12), f"{rng:.0f}{self.cfg.units}")

        # cross hairs
        p.setPen(QPen(COL_GRID, 1))
        p.drawLine(int(cx - radius), int(cy), int(cx + radius), int(cy))
        p.drawLine(int(cx), int(cy - radius), int(cx), int(cy + radius))

        # compass labels
        p.setPen(QPen(COL_RING_TEXT))
        p.setFont(QFont("Consolas", 9, QFont.Bold))
        p.drawText(int(cx - 5), int(cy - radius - 8), "N")
        p.drawText(int(cx - 5), int(cy + radius + 18), "S")
        p.drawText(int(cx + radius + 6), int(cy + 4), "E")
        p.drawText(int(cx - radius - 18), int(cy + 4), "W")

        # center marker (home)
        p.setPen(QPen(COL_ACCENT, 1.5))
        p.drawLine(int(cx - 6), int(cy), int(cx + 6), int(cy))
        p.drawLine(int(cx), int(cy - 6), int(cx), int(cy + 6))

    def _draw_sweep(self, p, cx, cy, radius):
        p.save()
        p.translate(cx, cy)
        p.rotate(self.sweep_angle)
        path = QPainterPath()
        path.moveTo(0, 0)
        span = 45
        path.arcTo(-radius, -radius, radius * 2, radius * 2, 90, -span)
        path.closeSubpath()
        grad = QRadialGradient(0, 0, radius)
        grad.setColorAt(0.0, QColor(60, 255, 150, 80))
        grad.setColorAt(1.0, QColor(60, 255, 150, 0))
        p.setBrush(grad)
        p.setPen(Qt.NoPen)
        p.drawPath(path)
        p.setPen(QPen(COL_SWEEP, 1.5))
        p.drawLine(0, 0, 0, int(-radius))
        p.restore()

    def _draw_aircraft(self, p, cx, cy, radius):
        for ac in self.aircraft:
            if ac.distance_km > self.range_km:
                continue
            frac = ac.distance_km / self.range_km
            ang = math.radians(ac.bearing_deg)
            px = cx + math.sin(ang) * frac * radius
            py = cy - math.cos(ang) * frac * radius

            color = color_for(ac.icao24)

            # trail (older points fade out), drawn under the glyph
            self._draw_trail(p, ac, color, cx, cy, radius)

            # aircraft glyph rotated to its track
            p.save()
            p.translate(px, py)
            if ac.track_deg is not None:
                p.rotate(ac.track_deg)
            plane = QPolygonF([
                QPointF(0, -7),
                QPointF(5, 5),
                QPointF(0, 2),
                QPointF(-5, 5),
            ])
            p.setPen(QPen(color.darker(160), 1))
            p.setBrush(color)
            p.drawPolygon(plane)
            p.restore()

            # label: callsign in the flight's color, details dimmed
            p.setFont(QFont("Consolas", 7))
            p.setPen(QPen(color))
            p.drawText(int(px + 8), int(py - 2), ac.callsign)
            alt = f"{ac.altitude_ft // 100:03d}" if ac.altitude_ft is not None else "---"
            second = f"FL{alt}"
            if ac.destination:
                second += f" >{ac.destination}"
            p.setPen(QPen(COL_TEXT_DIM))
            p.drawText(int(px + 8), int(py + 8), second)

    def _project(self, lat, lon, cx, cy, radius):
        dist = haversine_km(self.cfg.latitude, self.cfg.longitude, lat, lon)
        if dist > self.range_km:
            return None
        brg = math.radians(bearing_deg(self.cfg.latitude, self.cfg.longitude, lat, lon))
        frac = dist / self.range_km
        return (cx + math.sin(brg) * frac * radius, cy - math.cos(brg) * frac * radius)

    def _draw_trail(self, p, ac, color, cx, cy, radius):
        entry = self.trails.get(ac.icao24)
        if not entry or len(entry["pts"]) < 2:
            return
        pts = []
        for (la, lo) in entry["pts"]:
            xy = self._project(la, lo, cx, cy, radius)
            if xy is not None:
                pts.append(xy)
        n = len(pts)
        for i in range(1, n):
            alpha = int(30 + 170 * (i / n))
            pen = QPen(QColor(color.red(), color.green(), color.blue(), alpha), 1.6)
            p.setPen(pen)
            p.drawLine(QPointF(*pts[i - 1]), QPointF(*pts[i]))

    def _draw_hud_text(self, p, size):
        p.setPen(QPen(COL_TEXT))
        p.setFont(QFont("Consolas", 9, QFont.Bold))
        p.drawText(12, 20, "HUD RADAR")

        p.setFont(QFont("Consolas", 8))
        p.setPen(QPen(COL_TEXT_DIM))
        lat = self.cfg.latitude
        lon = self.cfg.longitude
        p.drawText(12, 36, f"POS {lat:.4f}, {lon:.4f}")
        rng = km_to_units(self.range_km, self.cfg.units)
        p.drawText(12, 50, f"RNG {rng:.0f}{self.cfg.units}   AC {len(self.aircraft)}")

        # status + age bottom-left
        age = int(time.time() - self.last_update) if self.last_update else -1
        age_txt = f"{age}s ago" if age >= 0 else "--"
        if self.status == "live":
            stat_col = COL_ACCENT
        elif self.from_cache:
            stat_col = QColor(255, 200, 90)
        else:
            stat_col = QColor(255, 120, 120)
        p.setPen(QPen(stat_col))
        p.drawText(12, size - 14, f"[{self.status}] via {self.source}  upd {age_txt}")
        p.setPen(QPen(COL_TEXT_DIM))
        p.setFont(QFont("Consolas", 7))
        ct = "ON" if self.cfg.window.click_through else "OFF"
        p.drawText(12, size - 2, f"Esc quit  C click-through:{ct}  L list  +/- zoom")

    def _draw_list(self, p, size):
        x0 = size + 12
        p.setPen(QPen(COL_ACCENT))
        p.setFont(QFont("Consolas", 9, QFont.Bold))
        p.drawText(x0, 20, "CONTACTS")
        p.setFont(QFont("Consolas", 8))
        p.setPen(QPen(COL_TEXT_DIM))
        p.drawText(x0, 34, "CALLSIGN SRC>DST  ALT   SPD   ETA")

        y = 52
        ordered = sorted(
            self.aircraft,
            key=lambda a: (a.eta_hours is None, a.eta_hours if a.eta_hours is not None else 0.0),
        )
        for ac in ordered[:24]:
            src = (ac.origin or "?")[:3]
            dst = (ac.destination or "?")[:3]
            fl = f"FL{ac.altitude_ft // 100:03d}" if ac.altitude_ft is not None else "  ---"
            spd = f"{ac.speed_kt:>3}" if ac.speed_kt is not None else "---"
            eta = fmt_eta(ac.eta_hours)
            p.setFont(QFont("Consolas", 8))
            p.setPen(QPen(color_for(ac.icao24)))
            line = f"{ac.callsign:<8} {src:>3}>{dst:<3} {fl} {spd}kt {eta:>4}"
            p.drawText(x0, y, line)
            y += 15
            if y > size - 20:
                break


def main():
    app = QApplication(sys.argv)
    try:
        cfg = load_config(CONFIG_PATH)
    except Exception as exc:
        print(f"Failed to load config: {exc}", file=sys.stderr)
        return 1

    hud = RadarHud(cfg)
    hud.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
