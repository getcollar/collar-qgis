"""Stable layer identities across discovery, old projects, and refresh."""

import copy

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
