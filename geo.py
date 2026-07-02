"""Configuration loading and geodesy helpers for HUD Radar."""
from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from typing import Optional

import yaml

EARTH_RADIUS_KM = 6371.0088
KM_PER_NM = 1.852


@dataclass
class WindowConfig:
    size: int = 560
    opacity: float = 0.88
    always_on_top: bool = True
    click_through: bool = False
    x: Optional[int] = None
    y: Optional[int] = None


@dataclass
class OpenSkyConfig:
    username: str = ""
    password: str = ""


@dataclass
class DataConfig:
    source: str = "opensky"
    fallback: Optional[str] = "adsblol"
    cache_max_age_seconds: int = 180


@dataclass
class Config:
    latitude: float = 47.6062
    longitude: float = -122.3321
    radius_km: float = 100.0
    refresh_seconds: int = 10
    units: str = "km"
    window: WindowConfig = field(default_factory=WindowConfig)
    opensky: OpenSkyConfig = field(default_factory=OpenSkyConfig)
    data: DataConfig = field(default_factory=DataConfig)


def load_config(path: str) -> Config:
    """Read config.yaml from disk. Missing keys fall back to defaults."""
    if not os.path.exists(path):
        raise FileNotFoundError(f"Config file not found: {path}")

    with open(path, "r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}

    win = raw.get("window", {}) or {}
    osk = raw.get("opensky", {}) or {}
    dat = raw.get("data", {}) or {}

    cfg = Config(
        latitude=float(raw.get("latitude", 47.6062)),
        longitude=float(raw.get("longitude", -122.3321)),
        radius_km=float(raw.get("radius_km", 100.0)),
        refresh_seconds=max(5, int(raw.get("refresh_seconds", 10))),
        units=str(raw.get("units", "km")).lower(),
        window=WindowConfig(
            size=int(win.get("size", 560)),
            opacity=float(win.get("opacity", 0.88)),
            always_on_top=bool(win.get("always_on_top", True)),
            click_through=bool(win.get("click_through", False)),
            x=win.get("x"),
            y=win.get("y"),
        ),
        opensky=OpenSkyConfig(
            username=str(osk.get("username", "") or ""),
            password=str(osk.get("password", "") or ""),
        ),
        data=DataConfig(
            source=str(dat.get("source", "opensky") or "opensky").lower(),
            fallback=(str(dat["fallback"]).lower()
                      if dat.get("fallback") not in (None, "", "null") else None),
            cache_max_age_seconds=max(0, int(dat.get("cache_max_age_seconds", 180))),
        ),
    )
    return cfg


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two points, in kilometers."""
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlambda / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Initial compass bearing from point 1 to point 2, 0..360 clockwise from North."""
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dlambda = math.radians(lon2 - lon1)
    x = math.sin(dlambda) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dlambda)
    return (math.degrees(math.atan2(x, y)) + 360.0) % 360.0


def bounding_box(lat: float, lon: float, radius_km: float):
    """Return (lamin, lomin, lamax, lomax) box that contains the radius circle."""
    dlat = radius_km / 111.32
    dlon = radius_km / (111.32 * max(0.01, math.cos(math.radians(lat))))
    return (lat - dlat, lon - dlon, lat + dlat, lon + dlon)


def km_to_units(km: float, units: str) -> float:
    return km / KM_PER_NM if units == "nm" else km
