"""Live flight data with a multi-source pipeline and on-disk cache.

Providers:
  - OpenSkyProvider  (opensky-network.org, optional credentials)
  - AdsbLolProvider  (adsb.lol community feed, free, no login)

FlightClient tries the primary source, then the configured fallback, and finally
falls back to the last successful result cached on disk (so a rate-limit hiccup
doesn't blank the radar).
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass
from typing import List, Optional

import requests

from geo import bearing_deg, bounding_box, haversine_km

OPENSKY_URL = "https://opensky-network.org/api/states/all"
ADSBLOL_URL = "https://api.adsb.lol/v2/point/{lat}/{lon}/{dist_nm}"
ADSBDB_URL = "https://api.adsbdb.com/v0/callsign/{callsign}"
KM_PER_NM = 1.852
ROUTE_TTL = 3600.0      # routes rarely change; cache for an hour
ROUTE_MISS_TTL = 600.0  # remember "no route found" for 10 min
ROUTE_LOOKUPS_PER_POLL = 15  # cap new lookups per refresh to stay responsive
CACHE_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), ".cache", "flights.json"
)


@dataclass
class Aircraft:
    icao24: str
    callsign: str
    country: str
    lat: float
    lon: float
    baro_alt_m: Optional[float]
    geo_alt_m: Optional[float]
    on_ground: bool
    velocity_ms: Optional[float]
    track_deg: Optional[float]
    vert_rate_ms: Optional[float]
    squawk: Optional[str]
    # Route (filled in by the route lookup, best-effort):
    origin: str = ""
    destination: str = ""
    dest_lat: Optional[float] = None
    dest_lon: Optional[float] = None
    # Derived relative to home:
    distance_km: float = 0.0
    bearing_deg: float = 0.0

    @property
    def altitude_ft(self) -> Optional[int]:
        alt = self.geo_alt_m if self.geo_alt_m is not None else self.baro_alt_m
        return int(alt * 3.28084) if alt is not None else None

    @property
    def speed_kt(self) -> Optional[int]:
        return int(self.velocity_ms * 1.94384) if self.velocity_ms is not None else None

    @property
    def climb_fpm(self) -> Optional[int]:
        return int(self.vert_rate_ms * 196.850) if self.vert_rate_ms is not None else None

    @property
    def eta_hours(self) -> Optional[float]:
        """Estimated hours to arrival = remaining distance / ground speed."""
        if self.dest_lat is None or self.dest_lon is None:
            return None
        if not self.velocity_ms or self.velocity_ms < 25:  # ~50 kt floor
            return None
        remaining_km = haversine_km(self.lat, self.lon, self.dest_lat, self.dest_lon)
        speed_kmh = self.velocity_ms * 3.6
        if speed_kmh <= 0:
            return None
        return remaining_km / speed_kmh

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Aircraft":
        fields = cls.__dataclass_fields__
        return cls(**{k: v for k, v in d.items() if k in fields})


@dataclass
class FetchResult:
    aircraft: List[Aircraft]
    source: str          # "opensky", "adsblol", "cache", or "none"
    from_cache: bool = False
    age_seconds: int = 0
    error: Optional[str] = None


def _ft_to_m(ft) -> Optional[float]:
    try:
        return float(ft) / 3.28084
    except (TypeError, ValueError):
        return None


def _finalize(raw: List[Aircraft], lat: float, lon: float, radius_km: float) -> List[Aircraft]:
    """Attach distance/bearing relative to home and filter to the radius."""
    out: List[Aircraft] = []
    for ac in raw:
        if ac.lat is None or ac.lon is None:
            continue
        if ac.on_ground:
            continue
        dist = haversine_km(lat, lon, ac.lat, ac.lon)
        if dist > radius_km:
            continue
        ac.distance_km = dist
        ac.bearing_deg = bearing_deg(lat, lon, ac.lat, ac.lon)
        out.append(ac)
    out.sort(key=lambda a: a.distance_km)
    return out


class OpenSkyProvider:
    name = "opensky"

    def __init__(self, session: requests.Session, username: str = "", password: str = "",
                 timeout: float = 12.0):
        self.session = session
        self.timeout = timeout
        self.auth = (username, password) if username and password else None

    def fetch(self, lat: float, lon: float, radius_km: float) -> List[Aircraft]:
        lamin, lomin, lamax, lomax = bounding_box(lat, lon, radius_km)
        params = {"lamin": lamin, "lomin": lomin, "lamax": lamax, "lomax": lomax}
        resp = self.session.get(OPENSKY_URL, params=params, auth=self.auth,
                                timeout=self.timeout)
        resp.raise_for_status()
        states = (resp.json() or {}).get("states") or []
        raw: List[Aircraft] = []
        for s in states:
            try:
                raw.append(Aircraft(
                    icao24=(s[0] or "").strip(),
                    callsign=(s[1] or "").strip() or "??????",
                    country=(s[2] or "").strip(),
                    lat=s[6], lon=s[5],
                    baro_alt_m=s[7], geo_alt_m=s[13],
                    on_ground=bool(s[8]),
                    velocity_ms=s[9], track_deg=s[10], vert_rate_ms=s[11],
                    squawk=(s[14] or None),
                ))
            except (IndexError, TypeError):
                continue
        return raw


class AdsbLolProvider:
    name = "adsblol"

    def __init__(self, session: requests.Session, timeout: float = 12.0):
        self.session = session
        self.timeout = timeout

    def fetch(self, lat: float, lon: float, radius_km: float) -> List[Aircraft]:
        dist_nm = min(250, max(1, round(radius_km / KM_PER_NM)))
        url = ADSBLOL_URL.format(lat=lat, lon=lon, dist_nm=dist_nm)
        resp = self.session.get(url, timeout=self.timeout,
                                headers={"Accept": "application/json"})
        resp.raise_for_status()
        acs = (resp.json() or {}).get("ac") or []
        raw: List[Aircraft] = []
        for a in acs:
            try:
                alt_baro = a.get("alt_baro")
                on_ground = isinstance(alt_baro, str) and alt_baro.lower() == "ground"
                gs = a.get("gs")
                baro_rate = a.get("baro_rate")
                raw.append(Aircraft(
                    icao24=(a.get("hex") or "").strip(),
                    callsign=(a.get("flight") or "").strip() or "??????",
                    country="",
                    lat=a.get("lat"), lon=a.get("lon"),
                    baro_alt_m=(None if on_ground else _ft_to_m(alt_baro)),
                    geo_alt_m=_ft_to_m(a.get("alt_geom")),
                    on_ground=on_ground,
                    velocity_ms=(float(gs) * 0.514444 if gs is not None else None),
                    track_deg=a.get("track"),
                    vert_rate_ms=(float(baro_rate) / 196.850 if baro_rate is not None else None),
                    squawk=(str(a.get("squawk")) if a.get("squawk") else None),
                ))
            except (TypeError, ValueError):
                continue
        return raw


class FlightClient:
    def __init__(self, cfg, timeout: float = 12.0):
        self.cfg = cfg
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "hud-radar/1.0"})
        self.timeout = timeout
        self._route_cache: dict = {}  # callsign -> (origin, dest, dlat, dlon, ts)
        self._providers = {
            "opensky": OpenSkyProvider(
                self.session, cfg.opensky.username, cfg.opensky.password, timeout
            ),
            "adsblol": AdsbLolProvider(self.session, timeout),
        }

    def _order(self) -> List[str]:
        order = [self.cfg.data.source]
        if self.cfg.data.fallback and self.cfg.data.fallback not in order:
            order.append(self.cfg.data.fallback)
        return [s for s in order if s in self._providers]

    def fetch(self, lat: float, lon: float, radius_km: float) -> FetchResult:
        last_err: Optional[str] = None
        for name in self._order():
            try:
                raw = self._providers[name].fetch(lat, lon, radius_km)
                aircraft = _finalize(raw, lat, lon, radius_km)
                self._enrich_routes(aircraft)
                self._write_cache(aircraft, lat, lon, radius_km, name)
                return FetchResult(aircraft=aircraft, source=name)
            except Exception as exc:  # try the next source
                last_err = f"{name}: {exc}"

        # All live sources failed - fall back to disk cache.
        cached = self._read_cache(lat, lon, radius_km)
        if cached is not None:
            return cached
        return FetchResult(aircraft=[], source="none", error=last_err or "no data")

    # ---------- route / origin-destination enrichment ----------
    def _enrich_routes(self, aircraft: List[Aircraft]):
        """Look up origin/destination airports via adsbdb (best-effort, cached)."""
        now = time.time()
        need = []
        for ac in aircraft:
            cs = ac.callsign.strip()
            if not cs or cs == "??????":
                continue
            cached = self._route_cache.get(cs)
            if cached and now - cached[4] < (ROUTE_TTL if cached[1] else ROUTE_MISS_TTL):
                ac.origin, ac.destination, ac.dest_lat, ac.dest_lon = cached[:4]
            else:
                need.append(ac)

        for ac in need[:ROUTE_LOOKUPS_PER_POLL]:
            cs = ac.callsign.strip()
            origin = dest = ""
            dlat = dlon = None
            try:
                resp = self.session.get(
                    ADSBDB_URL.format(callsign=cs), timeout=6,
                    headers={"Accept": "application/json"},
                )
                if resp.status_code == 200:
                    fr = ((resp.json() or {}).get("response") or {}).get("flightroute") or {}
                    o = fr.get("origin") or {}
                    d = fr.get("destination") or {}
                    origin = o.get("iata_code") or o.get("icao_code") or ""
                    dest = d.get("iata_code") or d.get("icao_code") or ""
                    dlat = d.get("latitude")
                    dlon = d.get("longitude")
            except Exception:
                continue  # routes are optional; leave for next poll
            ac.origin, ac.destination, ac.dest_lat, ac.dest_lon = origin, dest, dlat, dlon
            self._route_cache[cs] = (origin, dest, dlat, dlon, now)

    # ---------- disk cache ----------
    def _write_cache(self, aircraft, lat, lon, radius_km, source):
        if self.cfg.data.cache_max_age_seconds <= 0:
            return
        try:
            os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
            payload = {
                "time": time.time(),
                "lat": lat, "lon": lon, "radius_km": radius_km,
                "source": source,
                "aircraft": [a.to_dict() for a in aircraft],
            }
            with open(CACHE_FILE, "w", encoding="utf-8") as fh:
                json.dump(payload, fh)
        except OSError:
            pass

    def _read_cache(self, lat, lon, radius_km) -> Optional[FetchResult]:
        max_age = self.cfg.data.cache_max_age_seconds
        if max_age <= 0 or not os.path.exists(CACHE_FILE):
            return None
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as fh:
                payload = json.load(fh)
        except (OSError, ValueError):
            return None

        age = int(time.time() - payload.get("time", 0))
        if age > max_age:
            return None
        # Only reuse if roughly the same vantage point.
        if haversine_km(lat, lon, payload.get("lat", lat), payload.get("lon", lon)) > 1.0:
            return None

        aircraft = [Aircraft.from_dict(d) for d in payload.get("aircraft", [])]
        aircraft = [a for a in aircraft if a.distance_km <= radius_km]
        return FetchResult(aircraft=aircraft, source="cache",
                           from_cache=True, age_seconds=age)
