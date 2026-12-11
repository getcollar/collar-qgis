"""Stable layer identities across discovery, old projects, and refresh."""

import copy
import re

# Labels match Collar Maps: Drill holes / Disturbance / Actual disturbance.
OPERATIONAL_LAYERS = [
    {'id': 'holes', 'name': 'Drill holes', 'entityType': 'hole', 'geometry': 'Point'},
    {
        'id': 'proposed_pad',
        'name': 'Proposed pads',
        'entityType': 'proposed_pad',
        'geometry': 'MultiPolygon',
    },
    {
        'id': 'proposed_sump',
        'name': 'Proposed sumps',
        'entityType': 'proposed_sump',
        'geometry': 'MultiPolygon',
    },
    {
        'id': 'disturbance',
        'name': 'Actual disturbance',
        'entityType': 'disturbance',
        'geometry': 'MultiPolygon',
    },
]
OPERATIONAL_IDS = {item['id'] for item in OPERATIONAL_LAYERS}

# Maps' Rehabilitation view: actual disturbance footprints coloured by rehab status.
# Derived client-side from the Actual disturbance source, so no extra endpoint is needed.
REHAB_LAYER_ID = 'rehab'
REHAB_LAYER_NAME = 'Rehabilitation'
# Hole footprints use pending/in_progress/complete; independent disturbance adds
# in_use and retained. Anything else (for example a hole with no rehab) is omitted.
REHAB_STATUSES = ('in_use', 'pending', 'in_progress', 'complete', 'retained')

# Collar disturbance types. Older servers labelled hole footprints `drill_pad`.
DRILL_SITE_TYPES = ('drill_site', 'drill_pad')

# QGIS layer-tree nesting mirrors Maps categories (project-scoped only).
DRILL_HOLES_GROUP = 'Drill holes'
DISTURBANCE_GROUP = 'Disturbance'
PROJECT_LAYERS_GROUP = 'Project layers'
GLOBAL_LAYERS_GROUP = 'Collar · Global layers'
DISTURBANCE_IDS = {'proposed_pad', 'proposed_sump', 'disturbance', REHAB_LAYER_ID}
# Draw/tree order within the project group: holes, proposed, actual, rehabilitation.
OPERATIONAL_RANK = {
    'holes': 0,
    'proposed_pad': 1,
    'proposed_sump': 2,
    'disturbance': 3,
    REHAB_LAYER_ID: 4,
}
READ_ONLY_OPERATIONAL_IDS = OPERATIONAL_IDS | {REHAB_LAYER_ID}

LEGACY_CATEGORY_MAP = {
    'clearing': 'work_area',
    'rehab_area': 'work_area',
    'pad_boundary': 'work_area',
}
LEGACY_OPERATIONAL_NAMES = {
    'Drillholes': 'Drill holes',
    'Recorded disturbance': 'Actual disturbance',
}

# Aligns with server QGIS_SPATIAL_KINDS plus managed Tracks.
EDITABLE_KINDS = [
    ('managed_tracks', 'Tracks'),
    ('work_area', 'Work areas'),
    ('boundary', 'Boundaries'),
    ('hazard', 'Hazards'),
    ('annotation', 'Annotations'),
    ('marker', 'Markers / POIs'),
    ('other', 'Other'),
]
EDITABLE_KIND_IDS = [item[0] for item in EDITABLE_KINDS]


def migrate_category(category):
    """Map retired spatial kinds onto current QGIS_SPATIAL_KINDS."""
    return LEGACY_CATEGORY_MAP.get(category, category)


def is_global_layer(spec):
    return isinstance(spec, dict) and spec.get('scope') == 'organisation'


def is_cloud_category(category):
    """Cloud vector/reference layers, project or global (category ``cloud:<id>``)."""
    return isinstance(category, str) and category.startswith('cloud:')


def is_project_cloud_layer(spec_or_category):
    if isinstance(spec_or_category, dict):
        if is_global_layer(spec_or_category):
            return False
        category = spec_or_category.get('id')
    else:
        category = spec_or_category
    return isinstance(category, str) and category.startswith('cloud:')


def project_tree_subgroup(category, scope='project'):
    """Nested Maps-aligned subgroup under the project Collar group, or None."""
    if scope == 'organisation':
        return None
    category = migrate_category(category)
    if category == 'holes':
        return DRILL_HOLES_GROUP
    if category in DISTURBANCE_IDS:
        return DISTURBANCE_GROUP
    if isinstance(category, str) and category.startswith('cloud:'):
        return PROJECT_LAYERS_GROUP
    return None


def cloud_layer_id(spec_or_category):
    value = spec_or_category.get('id') if isinstance(spec_or_category, dict) else spec_or_category
    if isinstance(value, str) and value.startswith('cloud:'):
        return value[6:]
    return None


def operational_display_name(spec):
    name = spec.get('name') or spec.get('id') or 'Layer'
    layer_id = spec.get('id')
    for item in OPERATIONAL_LAYERS:
        if item['id'] == layer_id:
            return item['name']
    return LEGACY_OPERATIONAL_NAMES.get(name, name)


def rehab_spec(disturbance):
    """Read-only Rehabilitation view over the Actual disturbance source."""
    return {
        'id': REHAB_LAYER_ID,
        'name': REHAB_LAYER_NAME,
        'entityType': 'disturbance',
        'geometry': 'MultiPolygon',
        'editable': False,
        'source': disturbance['source'],
    }


def discovery_display_name(spec):
    """Human label for the dock layer list, including Maps category prefixes."""
    name = (
        operational_display_name(spec)
        if spec.get('id') in OPERATIONAL_IDS
        else (spec.get('name') or spec.get('id') or 'Layer')
    )
    if spec.get('id') == 'marker':
        name = 'Markers / POIs'
    if is_global_layer(spec):
        group = spec.get('groupName')
        prefix = 'Global layers · ' + group + ' · ' if group else 'Global layers · '
        return prefix + name
    if is_project_cloud_layer(spec):
        return PROJECT_LAYERS_GROUP + ' · ' + name
    subgroup = project_tree_subgroup(spec.get('id'), 'project')
    if subgroup and subgroup != name:
        return subgroup + ' · ' + name
    return name


def ordered_discovery_layers(layers):
    """Operational first, then editable/features, project cloud, globals last."""
    operational = []
    features = []
    project_cloud = []
    global_layers = []
    for spec in layers:
        for part in separated_specs(spec):
            if is_global_layer(part):
                global_layers.append(part)
            elif is_project_cloud_layer(part):
                project_cloud.append(part)
            elif part.get('id') in READ_ONLY_OPERATIONAL_IDS:
                operational.append(part)
            else:
                features.append(part)
    disturbance = next(
        (item for item in operational if item.get('id') == 'disturbance' and item.get('source')),
        None,
    )
    if disturbance and not any(item.get('id') == REHAB_LAYER_ID for item in operational):
        operational.append(rehab_spec(disturbance))
    operational.sort(key=lambda item: OPERATIONAL_RANK.get(item.get('id'), 99))
    project_cloud.sort(key=lambda item: (str(item.get('name') or ''), str(item.get('id') or '')))
    global_layers.sort(
        key=lambda item: (
            str(item.get('groupName') or ''),
            str(item.get('name') or ''),
            str(item.get('id') or ''),
        )
    )
    return operational + features + project_cloud + global_layers


def separated_specs(spec):
    if spec['id'] != 'operational':
        return [spec]
    return [
        dict(item, editable=False, source=spec['source'].split('?')[0] + '?layer=' + item['id'])
        for item in OPERATIONAL_LAYERS
    ]


def layer_features(spec, features):
    selected = []
    operational = bool(spec.get('entityType')) or spec.get('id') == 'operational'
    for original in features:
        properties = original.get('properties', {})
        if operational and properties.get('entity_type') == 'rig':
            continue
        if spec.get('entityType') and properties.get('entity_type') != spec['entityType']:
            continue
        if spec.get('id') == REHAB_LAYER_ID and properties.get('rehabStatus') not in REHAB_STATUSES:
            continue
        feature = copy.deepcopy(original)
        if operational:
            for key in [
                'assignedRigId',
                'rigCode',
                'rigStatus',
                'isCurrentRigHole',
                'rigNextHoleId',
            ]:
                feature.get('properties', {}).pop(key, None)
        # One polygon layer per purpose, even when footprints have multiple parts.
        if spec.get('geometry') == 'MultiPolygon' and feature['geometry']['type'] == 'Polygon':
            feature['geometry'] = {
                'type': 'MultiPolygon',
                'coordinates': [feature['geometry']['coordinates']],
            }
        selected.append(feature)
    return selected


# KML/KMZ folders --------------------------------------------------------------
# The Collar web importer keeps each KML feature's folder path in this property
# ("Stage 1 / Tracks"). Cloud vector layers load one QGIS layer per folder and
# shape, so nested KML layers stay separate as they do in Google Earth.
FOLDER_PROPERTY = 'collarFolder'
NO_FOLDER_LABEL = 'Not in a folder'
_FAMILIES = {
    'Point': 'point',
    'MultiPoint': 'point',
    'LineString': 'line',
    'MultiLineString': 'line',
    'Polygon': 'polygon',
    'MultiPolygon': 'polygon',
}
# One canonical QGIS geometry type per shape, so single and multi-part features
# from the same folder share a layer.
CANONICAL_GEOMETRY = {'point': 'Point', 'line': 'MultiLineString', 'polygon': 'MultiPolygon'}
GEOMETRY_LABELS = {'Point': 'Points', 'MultiLineString': 'Lines', 'MultiPolygon': 'Areas'}


def folder_of(feature):
    value = (feature.get('properties') or {}).get(FOLDER_PROPERTY)
    return value if isinstance(value, str) else ''


def _parts(geometry, depth=0):
    if not isinstance(geometry, dict) or depth > 8:
        return []
    if geometry.get('type') == 'GeometryCollection':
        return [
            part for child in geometry.get('geometries') or [] for part in _parts(child, depth + 1)
        ]
    return [geometry] if geometry.get('type') in _FAMILIES else []


def normalise_collections(features):
    """Split GeometryCollections (KML MultiGeometry) into standard geometries.

    QGIS cannot draw a GeometryCollection layer, so a multi-part KML track would
    otherwise load as an empty layer. Same-shape parts merge into one Multi*
    feature; mixed collections split into one feature per shape.
    """
    result = []
    for feature in features:
        geometry = feature.get('geometry') if isinstance(feature, dict) else None
        if not isinstance(geometry, dict):
            continue
        if geometry.get('type') != 'GeometryCollection':
            result.append(feature)
            continue
        by_family = {}
        for part in _parts(geometry):
            by_family.setdefault(_FAMILIES[part['type']], []).append(part)
        for index, (family, parts) in enumerate(by_family.items()):
            item = copy.deepcopy(feature)
            if index:
                item.pop('id', None)
            if len(parts) == 1:
                item['geometry'] = parts[0]
            else:
                coordinates = []
                for part in parts:
                    if part['type'].startswith('Multi'):
                        coordinates.extend(part['coordinates'])
                    else:
                        coordinates.append(part['coordinates'])
                item['geometry'] = {
                    'type': 'Multi'
                    + {'point': 'Point', 'line': 'LineString', 'polygon': 'Polygon'}[family],
                    'coordinates': coordinates,
                }
            result.append(item)
    return result


def canonical_features(features):
    """Normalise collections, then fit each feature to its shape's canonical type."""
    result = []
    for feature in normalise_collections(features):
        geometry = feature['geometry']
        kind = geometry.get('type')
        if kind == 'MultiPoint':
            for index, point in enumerate(geometry.get('coordinates') or []):
                item = copy.deepcopy(feature)
                if index:
                    item.pop('id', None)
                item['geometry'] = {'type': 'Point', 'coordinates': point}
                result.append(item)
        elif kind in ('LineString', 'Polygon'):
            item = dict(feature)
            item['geometry'] = {'type': 'Multi' + kind, 'coordinates': [geometry['coordinates']]}
            result.append(item)
        elif kind in _FAMILIES:
            result.append(feature)
    return result


def cloud_layer_groups(features):
    """{(folder, geometry): features} in file order for a cloud vector layer."""
    groups = {}
    for feature in canonical_features(features):
        groups.setdefault((folder_of(feature), feature['geometry']['type']), []).append(feature)
    return groups


def cloud_layer_features(features, folder, geometry):
    """Features for one connected cloud layer (refresh/reload)."""
    return cloud_layer_groups(features).get((folder, geometry), [])


def cloud_folder_layer_name(folder, geometry, shapes):
    """Layer name inside a cloud layer's folder group: "Stage 1" or "Stage 1 · Lines"."""
    label = folder or NO_FOLDER_LABEL
    if shapes > 1:
        label += ' · ' + GEOMETRY_LABELS.get(geometry, geometry)
    return label


# Collar Maps defaults for a cloud reference layer with no saved style.
CLOUD_STYLE_DEFAULTS = {
    'color': '#7c3aed',
    'fillOpacity': 0.18,
    'lineWidth': 1.6,
    'pointRadius': 4.0,
    'labelField': None,
    'opacity': 1.0,
}
_HEX_COLOUR = re.compile(r'#[0-9a-fA-F]{6}\Z')


def cloud_style(style=None, opacity=None):
    """Collar Maps display settings for a cloud layer, with Maps defaults for gaps."""
    style = style if isinstance(style, dict) else {}

    def number(value, default, low, high):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
            return default
        return float(min(high, max(low, value)))

    colour = style.get('color')
    label = style.get('labelField')
    if opacity is None:
        opacity = style.get('opacity')
    return {
        'color': colour.lower()
        if isinstance(colour, str) and _HEX_COLOUR.match(colour)
        else CLOUD_STYLE_DEFAULTS['color'],
        'fillOpacity': number(style.get('fillOpacity'), CLOUD_STYLE_DEFAULTS['fillOpacity'], 0, 1),
        'lineWidth': number(style.get('lineWidth'), CLOUD_STYLE_DEFAULTS['lineWidth'], 0.5, 12),
        'pointRadius': number(style.get('pointRadius'), CLOUD_STYLE_DEFAULTS['pointRadius'], 1, 20),
        'labelField': label if isinstance(label, str) and 0 < len(label) <= 80 else None,
        'opacity': number(opacity, CLOUD_STYLE_DEFAULTS['opacity'], 0, 1),
    }
