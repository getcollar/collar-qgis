"""Pure helpers for how far Esri World Imagery can zoom (no QGIS imports).

QGIS loads Esri tiles directly. Esri has no imagery at the closest zooms over much
of remote Australia, so the layer's zmax is capped at the deepest level that exists
near the area of interest; QGIS then enlarges that level itself instead of asking
for tiles Esri does not have.
"""

from math import asinh, log2, pi, radians, tan

TILES = (
    'https://services.arcgisonline.com/ArcGIS/rest/services/'
    'World_Imagery/MapServer/tile/{z}/{y}/{x}?blankTile=false'
)
MAX_ZOOM = 19
# Esri imagery is effectively continuous across Australia at and below this level.
PROBE_FLOOR = 16
# Used until coverage has been checked: z17 exists across nearly all of Australia.
DEFAULT_ZMAX = 17
# Below this canvas zoom the layer's zmax does not affect what is drawn.
VIEW_PROBE_MIN_ZOOM = 15
_MAX_LAT = 85.05112878
_EQUATOR_METRES_PER_PIXEL = 156543.03392804097


def clamp_zmax(value):
    try:
        zoom = int(value)
    except (TypeError, ValueError):
        return DEFAULT_ZMAX
    return max(PROBE_FLOOR, min(MAX_ZOOM, zoom))


def tile_for(lon, lat, z):
    n = 2**z
    lat = max(-_MAX_LAT, min(_MAX_LAT, lat))
    x = int((lon + 180.0) / 360.0 * n)
    y = int((1.0 - asinh(tan(radians(lat))) / pi) / 2.0 * n)
    return max(0, min(n - 1, x)), max(0, min(n - 1, y))


def sample_points(west, south, east, north):
    """Centre plus four inner points, so one corner cannot decide the whole area."""
    lon = (west + east) / 2.0
    lat = (south + north) / 2.0
    points = [(lon, lat)]
    for fx in (0.25, 0.75):
        for fy in (0.25, 0.75):
            points.append((west + (east - west) * fx, south + (north - south) * fy))
    return points


def probe_keys(points, floor=PROBE_FLOOR, top=MAX_ZOOM):
    keys = []
    for z in range(floor + 1, top + 1):
        for lon, lat in points:
            key = (z,) + tile_for(lon, lat, z)
            if key not in keys:
                keys.append(key)
    return keys


def best_zoom(points, results, floor=PROBE_FLOOR, top=MAX_ZOOM):
    """Deepest level where every sample has imagery; None when nothing was answered.

    results maps (z, x, y) to True (tile exists), False (Esri has none) or None
    (no answer). A level is only used when every sample answered True.
    """
    if not any(value is not None for value in results.values()):
        return None
    for z in range(top, floor, -1):
        if all(results.get((z,) + tile_for(lon, lat, z)) is True for lon, lat in points):
            return z
    return floor


def view_zoom(metres_per_pixel):
    """Web Mercator zoom level for a canvas resolution in EPSG:3857 metres per pixel."""
    if metres_per_pixel <= 0:
        return MAX_ZOOM
    return log2(_EQUATOR_METRES_PER_PIXEL / metres_per_pixel)
