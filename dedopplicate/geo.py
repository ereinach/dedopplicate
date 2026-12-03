"""Local east/north frame around a region centre (equirectangular; fine for boxes < ~500 km)."""
from __future__ import annotations

import numpy as np

R = 6371008.8


class Frame:
    def __init__(self, lat0: float, lon0: float):
        self.lat0, self.lon0 = float(lat0), float(lon0)
        self.kx = R * np.cos(np.radians(self.lat0))

    def enu(self, lat, lon):
        return (np.radians(np.asarray(lon, float) - self.lon0) * self.kx,
                np.radians(np.asarray(lat, float) - self.lat0) * R)

    def lla(self, x, y):
        return (self.lat0 + np.degrees(np.asarray(y, float) / R),
                self.lon0 + np.degrees(np.asarray(x, float) / self.kx))


def box_area_km2(south, north, west, east):
    lat0 = (south + north) / 2
    return (north - south) * 111.2 * (east - west) * 111.2 * np.cos(np.radians(lat0))
