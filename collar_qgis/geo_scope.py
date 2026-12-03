"""Pure geographic helpers for basemap scoping (no QGIS imports)."""

from math import ceil, cos, log2, pi

DEFAULT_BUFFER_KM = 50
MIN_BUFFER_KM = 5
MAX_BUFFER_KM = 500
DEFAULT_PROVIDER = 'esri_imagery'
DEFAULT_SCOPE = 'project'

SCOPE_BOUNDS = {
    'australia': (112.5, -44.0, 154.0, -9.5),
    'wa': (112.5, -35.5, 129.0, -13.5),
    'sa': (129.0, -38.2, 141.0, -25.8),
    'nt': (129.0, -26.2, 138.2, -10.8),
    'qld': (137.8, -29.3, 153.6, -9.1),
    'nsw': (140.9, -37.6, 153.7, -28.1),
    'vic': (140.9, -39.3, 150.1, -33.9),
    'tas': (143.8, -43.8, 148.6, -39.4),
}

SCOPE_LABELS = [
    ('project', 'Project area'),
    ('australia', 'Australia'),
    ('wa', 'Western Australia'),
    ('sa', 'South Australia'),
    ('nt', 'Northern Territory'),
    ('qld', 'Queensland'),
    ('nsw', 'New South Wales'),
    ('vic', 'Victoria'),
    ('tas', 'Tasmania'),
]

PROVIDER_LABELS = [
    ('esri_imagery', 'Esri World Imagery'),
    ('esri_topo', 'Esri World Topographic'),
    ('osm', 'OpenStreetMap'),
]

LEGACY_BASEMAP_IDS = {'esri_world_imagery': 'esri_imagery'}


def clamp_buffer_km(value, default=DEFAULT_BUFFER_KM):
    try:
        buffer_km = float(value)
    except (TypeError, ValueError):
        buffer_km = default
    return max(MIN_BUFFER_KM, min(MAX_BUFFER_KM, buffer_km))


def resolve_provider_id(value):
    value = LEGACY_BASEMAP_IDS.get(value, value)
    known = {item[0] for item in PROVIDER_LABELS}
    return value if value in known else DEFAULT_PROVIDER


def resolve_scope_id(value):
    return value if value in dict(SCOPE_LABELS) else DEFAULT_SCOPE


def buffer_bounds(west, south, east, north, buffer_km):
    """Expand a WGS84 bounding box by roughly buffer_km in each direction."""
    buffer_km = clamp_buffer_km(buffer_km)
    mid_lat = (south + north) / 2.0
    lat_pad = buffer_km / 111.32
    cos_lat = max(0.2, abs(cos(mid_lat * pi / 180.0)))
    lon_pad = buffer_km / (111.32 * cos_lat)
    return (
        west - lon_pad,
        south - lat_pad,
        east + lon_pad,
        north + lat_pad,
    )


def zmin_for_span_degrees(width):
    width = max(float(width), 0.01)
    zoom = int(ceil(log2(360.0 / width))) - 1
    return max(0, min(10, zoom))
