"""
Gap 5 (health): how high is each hotel, and is it on a steep hill?

For knee pain, elderly guests and wheelchairs. Uses the free Copernicus height map (GLO-30, 30 m, ESA / AWS open data):
for every hotel it measures
    altitude_m          height above sea level at the hotel
    slope_pct           how steep the ground is around the hotel (a flat plane fitted to the heights within
                        SLOPE_RADIUS_M; 10% = 10 m up for every 100 m across)
    relief_m            highest minus lowest point within RELIEF_RADIUS_M (how much up and down around the hotel)
    climb_from_centre_m height of the hotel minus the height of its town centre (+ = the hotel is above the centre)
    centre_km           straight line to the town centre

Usage (needs internet the first time: about 270 MB of height tiles are downloaded into <dem folder>):
    pip install tifffile imagecodecs
    python experiments/build_hills.py <hotels.csv> <town_centres.csv> <dem folder> [out folder]
hotels.csv needs booking_hotel_id, latitude, longitude, town; town_centres.csv is the preprocessing output
(town, centre_lat, centre_lng). Writes <out folder>/hotel_hills.csv (default: the current folder).
"""
import sys
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

TILE_URL = ("https://copernicus-dem-30m.s3.amazonaws.com/Copernicus_DSM_COG_10_{t}_DEM/"
            "Copernicus_DSM_COG_10_{t}_DEM.tif")
SL_TILES = [(la, lo) for la in range(5, 10) for lo in range(79, 82)]       # 1 x 1 degree tiles over Sri Lanka
PX = 3600                                                                    # pixels per degree (1 arc-second)
SLOPE_RADIUS_M = 100
RELIEF_RADIUS_M = 200
M_PER_DEG = 111_320.0


def tile_name(la, lo):
    return f"N{la:02d}_00_E{lo:03d}_00"


def download_tiles(folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for la, lo in SL_TILES:
        t = tile_name(la, lo)
        f = folder / f"cop_{t}.tif"
        if f.exists() or (folder / f"cop_{t}.none").exists():
            continue
        try:
            urllib.request.urlretrieve(TILE_URL.format(t=t), f)
            print("downloaded", f.name)
        except Exception as e:                   # tiles that are all sea do not exist (404)
            (folder / f"cop_{t}.none").write_text(str(e))


class HeightMap:
    """Heights in metres from the Copernicus tiles; global pixel (row, col) counted from 10N, 79E."""

    def __init__(self, folder):
        import tifffile
        self.tiles = {}
        for la, lo in SL_TILES:
            f = Path(folder) / f"cop_{tile_name(la, lo)}.tif"
            if f.exists():
                with tifffile.TiffFile(f) as t:
                    page = t.pages[0]
                    top, left = page.tags["ModelTiepointTag"].value[4], page.tags["ModelTiepointTag"].value[3]
                    assert (round(top), round(left)) == (la + 1, lo) and page.shape == (PX, PX), f
                    self.tiles[(la, lo)] = page.asarray().astype(np.float32)

    def at(self, rows, cols):
        """Heights at global pixel rows/cols (arrays); NaN outside the tiles."""
        rows, cols = np.asarray(rows), np.asarray(cols)
        out = np.full(rows.shape, np.nan, dtype=np.float32)
        la = 9 - rows // PX
        lo = 79 + cols // PX
        for key in set(zip(la.ravel().tolist(), lo.ravel().tolist())):
            a = self.tiles.get(key)
            if a is None:
                continue
            m = (la == key[0]) & (lo == key[1])
            out[m] = a[rows[m] % PX, cols[m] % PX]
        return out


def pixel(lat, lon):
    """Fractional global pixel of a point. The tiles are "pixel is point": pixel centres sit on whole arc-seconds,
    the top-left one exactly on the tile's corner."""
    return (10 - lat) * PX, (lon - 79) * PX


def measure(hm, lat, lon):
    r, c = pixel(lat, lon)
    r0, c0 = int(np.floor(r)), int(np.floor(c))
    fr, fc = r - r0, c - c0
    q = hm.at(np.array([[r0, r0], [r0 + 1, r0 + 1]]), np.array([[c0, c0 + 1], [c0, c0 + 1]]))
    alt = (q[0, 0] * (1 - fr) * (1 - fc) + q[0, 1] * (1 - fr) * fc + q[1, 0] * fr * (1 - fc) + q[1, 1] * fr * fc)
    dy = M_PER_DEG / PX                              # metres per pixel north-south
    dx = dy * np.cos(np.radians(lat))                # and east-west
    k = int(np.ceil(RELIEF_RADIUS_M / dx)) + 1
    rr, cc = np.mgrid[r0 - k:r0 + k + 1, c0 - k:c0 + k + 1]
    z = hm.at(rr, cc)
    y = -(rr - r) * dy                               # metres north of the hotel
    x = (cc - c) * dx                                # metres east
    d = np.hypot(x, y)
    near = (d <= SLOPE_RADIUS_M) & ~np.isnan(z)
    slope = np.nan
    if near.sum() >= 6:
        A = np.c_[x[near], y[near], np.ones(near.sum())]
        (a, b, _), *_ = np.linalg.lstsq(A, z[near], rcond=None)
        slope = 100 * float(np.hypot(a, b))
    ring = (d <= RELIEF_RADIUS_M) & ~np.isnan(z)
    relief = float(z[ring].max() - z[ring].min()) if ring.any() else np.nan
    return float(alt), slope, relief


def km(lat1, lon1, lat2, lon2):
    p = np.radians
    a = np.sin(p(lat2 - lat1) / 2) ** 2 + np.cos(p(lat1)) * np.cos(p(lat2)) * np.sin(p(lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * np.arcsin(np.sqrt(a))


def build(hotels, centres, hm):
    centres = centres.dropna(subset=["centre_lat", "centre_lng"]).set_index("town")
    cache = {}
    rows = []
    for h in hotels.itertuples(index=False):
        if h.latitude != h.latitude or h.longitude != h.longitude:
            continue
        alt, slope, relief = measure(hm, h.latitude, h.longitude)
        climb = ckm = np.nan
        if h.town in centres.index:
            c = centres.loc[h.town]
            if h.town not in cache:
                cache[h.town] = measure(hm, c.centre_lat, c.centre_lng)[0]
            climb = alt - cache[h.town]
            ckm = float(km(h.latitude, h.longitude, c.centre_lat, c.centre_lng))
        rows.append({"booking_hotel_id": h.booking_hotel_id, "altitude_m": round(alt, 1),
                     "slope_pct": round(slope, 1), "relief_m": round(relief, 1),
                     "climb_from_centre_m": round(climb, 1), "centre_km": round(ckm, 2)})
    return pd.DataFrame(rows)


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 1
    hotels = pd.read_csv(argv[0])
    centres = pd.read_csv(argv[1], encoding="utf-8-sig")
    out = Path(argv[3]) if len(argv) > 3 else Path(".")
    download_tiles(argv[2])
    hm = HeightMap(argv[2])
    print(f"{len(hm.tiles)} height tiles read")
    res = build(hotels.drop_duplicates("booking_hotel_id"), centres, hm)
    out.mkdir(parents=True, exist_ok=True)
    res.to_csv(out / "hotel_hills.csv", index=False)
    print(f"saved {out / 'hotel_hills.csv'}: {len(res)} hotels")
    print(res.describe().round(1).to_string())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
