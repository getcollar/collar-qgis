"""Pure geographic helpers for basemap scoping (no QGIS imports)."""

from math import ceil, cos, log2, pi

DEFAULT_BUFFER_KM = 25
MIN_BUFFER_KM = 5
MAX_BUFFER_KM = 50
DEFAULT_PROVIDER = 'esri_imagery'
DEFAULT_SCOPE = 'project'

SCOPE_LABELS = [
    ('project', 'Project area'),
]

PROVIDER_LABELS = [
    ('esri_imagery', 'Esri World Imagery'),
    ('esri_topo', 'Esri World Topographic'),
    ('osm', 'OpenStreetMap'),
]

LEGACY_BASEMAP_IDS = {'esri_world_imagery': 'esri_imagery'}
LEGACY_WIDE_SCOPES = {
    'australia',
    'wa',
    'sa',
    'nt',
    'qld',
    'nsw',
    'vic',
    'tas',
}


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
    return DEFAULT_SCOPE


def is_legacy_wide_scope(value):
    return str(value or '') in LEGACY_WIDE_SCOPES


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


def format_bbox(west, south, east, north):
    return '{:.6f},{:.6f},{:.6f},{:.6f}'.format(west, south, east, north)


def esri_tile_query(west, south, east, north):
    """Query string for Collar Esri tiles. The tile ticket is a request header, not a URL param."""
    return 'bbox=' + format_bbox(west, south, east, north)


def esri_provider_enabled(providers):
    """True unless Collar explicitly disabled Esri for this organisation."""
    if not isinstance(providers, dict):
        return True
    return providers.get('esri') is not False


def extents_intersect(first, second):
    """True when two WGS84 boxes (west, south, east, north) overlap."""
    if first is None or second is None:
        return False
    return (
        first[0] < second[2]
        and first[2] > second[0]
        and first[1] < second[3]
        and first[3] > second[1]
    )


def zmin_for_span_degrees(width):
    width = max(float(width), 0.01)
    zoom = int(ceil(log2(360.0 / width))) - 1
    return max(0, min(10, zoom))
