"""Persistent local working copies; snapshots and connection IDs never contain tokens."""

import hashlib
import json
import os
import uuid
from pathlib import Path

from qgis.core import (
    Qgis,
    QgsApplication,
    QgsCategorizedSymbolRenderer,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsDefaultValue,
    QgsEditorWidgetSetup,
    QgsFeature,
    QgsField,
    QgsFillSymbol,
    QgsGeometry,
    QgsJsonUtils,
    QgsLineSymbol,
    QgsMarkerSymbol,
    QgsPalLayerSettings,
    QgsProject,
    QgsRendererCategory,
    QgsRuleBasedRenderer,
    QgsSingleSymbolRenderer,
    QgsTextBufferSettings,
    QgsTextFormat,
    QgsVectorFileWriter,
    QgsVectorLayer,
    QgsVectorLayerSimpleLabeling,
)
from qgis.PyQt.QtCore import Qt, QVariant
from qgis.PyQt.QtGui import QColor, QFont

from .catalogue import (
    DISTURBANCE_GROUP,
    DRILL_HOLES_GROUP,
    DRILL_SITE_TYPES,
    GLOBAL_LAYERS_GROUP,
    OPERATIONAL_RANK,
    PROJECT_LAYERS_GROUP,
    READ_ONLY_OPERATIONAL_IDS,
    REHAB_LAYER_ID,
    cloud_style,
    is_cloud_category,
    migrate_category,
    project_tree_subgroup,
)
from .sync import acknowledge, changes_between, link_codes

FIELDS = [
    ('client_key', QVariant.String),
    ('id', QVariant.String),
    ('revision', QVariant.Int),
    ('kind', QVariant.String),
    ('name', QVariant.String),
    ('notes', QVariant.String),
    ('type', QVariant.String),
    ('stage', QVariant.String),
    ('status', QVariant.String),
    ('widthM', QVariant.Double),
    # Read-only mirrors of Collar Maps track fields (not in QGIS sync attributes).
    ('visibility', QVariant.String),
    ('disturbanceExcluded', QVariant.Bool),
    ('plannedDisturbance', QVariant.Bool),
    ('programId', QVariant.String),
    ('approvals', QVariant.String),
    ('clearances', QVariant.String),
    ('lengthM', QVariant.Double),
    ('fulfilled', QVariant.Bool),
    ('editable', QVariant.Bool),
    ('state', QVariant.String),
    ('qgis_revision', QVariant.String),
    ('details', QVariant.String),
]

TRACK_TYPE_STYLES = {
    'access_track': {'color': '#43946e', 'width': 3},
    'drill_access': {'color': '#5375b9', 'width': 3},
    'haul_road': {'color': '#ae7939', 'width': 4},
    'walking_track': {'color': '#9060aa', 'width': 2, 'dashed': True},
    'other': {'color': '#737c75', 'width': 3},
}
TRACK_TYPE_LABELS = {
    'access_track': 'Access Track',
    'drill_access': 'Drill Access',
    'haul_road': 'Haul Road',
    'walking_track': 'Walking Track',
    'other': 'Other',
}
TRACK_STAGE_LABELS = {'actual': 'Actual', 'proposed': 'Proposed'}
TRACK_STATUS_LABELS = {'private': 'Private', 'published': 'Published'}

# Collar Maps legend labels (OPERATIONAL_STATE_LABEL in @collar/shared).
HOLE_STATE_LABELS = {
    'planned': 'Planned',
    'preparation': 'Preparation',
    'ready': 'Drill Ready',
    'drilling': 'Drilling',
    'drilled': 'Drilled',
    'rehab_required': 'Rehab Pending',
    'complete': 'Complete',
}

# Actual disturbance by type, matching Maps fill/outline colours. Drill sites use
# the organisation's disturbance colours; the others are fixed Maps colours.
DISTURBANCE_TYPE_STYLES = [
    ('access_track', 'Access track footprints', '#c17a28', '#8a5520'),
    ('other', 'Other disturbance', '#8d6e4a', '#5d4a24'),
]
DRILL_SITE_LABEL = 'Drill site footprints'

# Rehabilitation view colours (Maps REHAB_STATUS_COLOR), in Maps legend order.
REHAB_STATUS_STYLES = [
    ('in_use', 'In use', '#c4a35a'),
    ('pending', 'Pending', '#d9c8a9'),
    ('in_progress', 'In progress', '#7a9e6e'),
    ('complete', 'Complete', '#3d6b4f'),
    ('retained', 'Retained', '#8a8175'),
]
REHAB_FILL_OPACITY = 0.45

# `details` holds the full Collar properties JSON on every working copy, so these
# expressions work even on layers created before a property existed.
DISTURBANCE_TYPE_EXPRESSION = 'map_get(json_to_map("details"), \'disturbanceType\')'
REHAB_STATUS_EXPRESSION = 'map_get(json_to_map("details"), \'rehabStatus\')'


def _area_symbol(colour, outline, opacity, dashed=False):
    fill = QColor(colour)
    fill.setAlphaF(opacity)
    return QgsFillSymbol.createSimple(
        {
            'color': ','.join(str(value) for value in fill.getRgb()),
            'outline_color': outline,
            'outline_style': 'dash' if dashed else 'solid',
            'outline_width': '1.5',
            'outline_width_unit': 'Pixel',
        }
    )


def _quoted(value):
    return "'" + str(value).replace("'", "''") + "'"


def _area_rules(expression, entries, fallback):
    """Rule-based area renderer: (values, label, symbol) entries plus an else rule."""
    root = QgsRuleBasedRenderer.Rule(None)
    for values, label, symbol in entries:
        rule = QgsRuleBasedRenderer.Rule(symbol)
        rule.setLabel(label)
        rule.setFilterExpression(
            '{} IN ({})'.format(expression, ', '.join(_quoted(value) for value in values))
        )
        root.appendChild(rule)
    label, symbol = fallback
    else_rule = QgsRuleBasedRenderer.Rule(symbol)
    else_rule.setLabel(label)
    else_rule.setIsElse(True)
    root.appendChild(else_rule)
    return QgsRuleBasedRenderer(root)


def _value_map_setup(options):
    return QgsEditorWidgetSetup('ValueMap', {'map': [{label: value} for value, label in options]})


def snapshot(layer):
    result = {}
    for feature in layer.getFeatures():
        if (
            not feature['client_key']
            or str(feature['client_key']) == 'NULL'
            or feature['client_key'] in result
        ):
            raise ValueError(
                'Every local feature needs a unique client_key. Use the QGIS feature form defaults.'
            )
        row = {name: feature[name] for name, _ in FIELDS}
        for name in row:
            if row[name] is None or str(row[name]) == 'NULL':
                row[name] = None
        row['geometry'] = json.loads(feature.geometry().asJson(15))
        result[feature['client_key']] = row
    return result


def stored(layer, key, default):
    return json.loads(layer.customProperty('collar/' + key, json.dumps(default)))


def pending(layer):
    identities = stored(layer, 'identities', {})
    changes = changes_between(stored(layer, 'baseline', {}), snapshot(layer), identities)
    layer.setCustomProperty('collar/identities', json.dumps(identities))
    return changes


def connected_layers(organisation=None, project=None):
    return [
        layer
        for layer in QgsProject.instance().mapLayers().values()
        if layer.customProperty('collar/managed', False)
        and not layer.customProperty('collar/legacy_archived', False)
        and (organisation is None or layer.customProperty('collar/organisation') == organisation)
        and (
            project is None
            or layer.customProperty('collar/project') == project
            # Organisation-wide reference layers stay available across projects.
            or layer.customProperty('collar/scope') == 'organisation'
        )
    ]


def dirty(layer):
    if layer.isEditable():
        return True
    if layer.readOnly():
        return False
    try:
        return bool(pending(layer))
    except ValueError:
        # Missing/duplicate client_key (or similar) — keep local data; never crash refresh.
        return True


def _provider_error(layer):
    provider = layer.dataProvider()
    last = provider.lastError() if provider is not None else ''
    return last.strip() if last else ''


def add_features(layer, features, kind, editing=False):
    additions = []
    for item in features:
        p = item.get('properties', {})
        feature = QgsFeature(layer.fields())
        geometry = QgsJsonUtils.geometryFromGeoJson(json.dumps(item['geometry']))
        if geometry.isEmpty():
            raise ValueError('A Collar feature has empty geometry')
        feature.setGeometry(geometry)
        identifier = str(item.get('id') or p.get('id') or uuid.uuid4())
        width = p.get('widthM')
        if width is None:
            width = p.get('width_m')
        track = kind == 'managed_tracks'
        length = p.get('lengthM')
        if length is None:
            length = p.get('length_m')
        values = [
            identifier,
            p.get('id', identifier),
            p.get('revision', 1),
            p.get('kind', kind),
            p.get('name') or p.get('holeCode') or p.get('holeId') or identifier,
            p.get('notes') if p.get('notes') is not None else p.get('description'),
            p.get('type') or ('access_track' if track else None),
            p.get('stage') or ('actual' if track else None),
            p.get('status') or ('published' if track else None),
            float(width) if isinstance(width, (int, float)) else None,
            p.get('visibility') if track else None,
            bool(p.get('disturbanceExcluded')) if track else None,
            bool(p.get('plannedDisturbance')) if track else None,
            p.get('programId') if track else None,
            link_codes(p.get('approvals')) if track else None,
            link_codes(p.get('clearances')) if track else None,
            float(length) if track and isinstance(length, (int, float)) else None,
            bool(p.get('fulfilled')) if track and 'fulfilled' in p else None,
            p.get('editable', False),
            p.get('operationalState') or p.get('state'),
            p.get('qgisRevision'),
            json.dumps(p),
        ]
        for (name, _), value in zip(FIELDS, values):
            feature.setAttribute(name, value)
        for key, value in p.items():
            if (
                key not in {name for name, _ in FIELDS}
                and layer.fields().indexFromName(key) >= 0
                and isinstance(value, (str, int, float, bool))
            ):
                feature.setAttribute(key, value)
        additions.append(feature)
    outcome = (
        layer.addFeatures(additions) if editing else layer.dataProvider().addFeatures(additions)
    )
    ok = outcome[0] if isinstance(outcome, tuple) else outcome
    if not ok:
        detail = _provider_error(layer)
        raise ValueError(
            'Could not save the local working layer' + (' (' + detail + ')' if detail else '')
        )
    layer.updateExtents()


DEFAULT_MAP_STYLE = {
    'holeColors': {
        'planned': '#9aa896',
        'preparation': '#d4a012',
        'ready': '#2e7d5b',
        'drilling': '#4f7ba2',
        'drilled': '#6b7f62',
        'rehab_required': '#d9c8a9',
        'complete': '#3e5b49',
    },
    'holeLabel': {'color': '#000000', 'haloColor': '#ffffff', 'size': 14},
    'layers': {
        'disturbance': '#d4a012',
        'disturbanceOutline': '#f5c84c',
        'proposedPad': '#5b7fb0',
        'proposedSump': '#c17a28',
    },
    'fillOpacity': {'disturbance': 0.24, 'proposedPad': 0.18, 'proposedSump': 0.4},
}
DEFAULT_FEATURE_STYLES = {
    'managed_tracks': {'color': '#43946e'},
    'clearing': {'color': '#8d6e4a'},  # legacy alias → work_area colours
    'work_area': {'color': '#8d6e4a'},
    'rehab_area': {'color': '#8d6e4a'},  # legacy alias → work_area colours
    'boundary': {'color': '#5b7fb0', 'dashed': True},
    'hazard': {'color': '#e85d04'},
    'annotation': {'color': '#a35fb0'},
    'marker': {'color': '#d0453b'},
    'other': {'color': '#6b7280'},
}


def _cloud_label_field(layer, wanted):
    if not wanted:
        return None
    names = [field.name() for field in layer.fields()]
    if wanted in names:
        return wanted
    return next((name for name in names if name.lower() == wanted.lower()), None)


def _style_cloud_layer(layer):
    """Draw a cloud reference layer with its Collar Maps colour, widths, opacity and labels."""
    try:
        stored_style = json.loads(layer.customProperty('collar/cloud_style') or '{}')
    except (TypeError, ValueError):
        stored_style = {}
    look = cloud_style(stored_style)
    colour = look['color']
    if layer.geometryType() == 2:
        fill = QColor(colour)
        fill.setAlphaF(look['fillOpacity'])
        symbol = QgsFillSymbol.createSimple(
            {
                'color': ','.join(str(value) for value in fill.getRgb()),
                'outline_color': colour,
                'outline_width': str(look['lineWidth']),
                'outline_width_unit': 'Pixel',
            }
        )
    elif layer.geometryType() == 1:
        symbol = QgsLineSymbol.createSimple(
            {
                'line_color': colour,
                'line_width': str(look['lineWidth']),
                'line_width_unit': 'Pixel',
            }
        )
    else:
        symbol = QgsMarkerSymbol.createSimple(
            {
                'color': colour,
                'outline_color': '#ffffff',
                'outline_width': '1',
                'outline_width_unit': 'Pixel',
                'size': str(look['pointRadius'] * 2),
                'size_unit': 'Pixel',
                'name': 'circle',
            }
        )
    layer.setRenderer(QgsSingleSymbolRenderer(symbol))
    layer.setOpacity(look['opacity'])
    field = _cloud_label_field(layer, look['labelField'])
    if field:
        labels = QgsPalLayerSettings()
        labels.fieldName = field
        text = QgsTextFormat()
        text.setFont(QFont('Open Sans'))
        text.setSize(11)
        text.setSizeUnit(Qgis.RenderUnit.Pixels)
        text.setColor(QColor('#111827'))
        halo = QgsTextBufferSettings()
        halo.setEnabled(True)
        halo.setSize(1.2)
        halo.setSizeUnit(Qgis.RenderUnit.Pixels)
        halo.setColor(QColor('#ffffff'))
        text.setBuffer(halo)
        labels.setFormat(text)
        layer.setLabeling(QgsVectorLayerSimpleLabeling(labels))
        layer.setLabelsEnabled(True)
    else:
        layer.setLabelsEnabled(False)


def set_cloud_style(layer, spec):
    """Remember the Collar Maps style sent with a cloud layer spec on the QGIS layer."""
    layer.setCustomProperty(
        'collar/cloud_style', json.dumps(cloud_style(spec.get('style'), spec.get('opacity')))
    )


def default_style(layer, config=None):
    config = config or stored(layer, 'style', {})
    style = {
        key: {**value, **config.get('mapStyle', {}).get(key, {})}
        for key, value in DEFAULT_MAP_STYLE.items()
    }
    feature_styles = {**DEFAULT_FEATURE_STYLES, **config.get('featureStyles', {})}
    category = layer.customProperty('collar/category')
    if layer.geometryType() == 0 and category in ['holes', 'operational']:
        categories = []
        for key, colour in style['holeColors'].items():
            symbol = QgsMarkerSymbol.createSimple(
                {
                    'name': 'circle',
                    'color': colour,
                    'outline_color': '#ffffff',
                    'outline_width': '1',
                    'outline_width_unit': 'Pixel',
                    'size': '9',
                    'size_unit': 'Pixel',
                }
            )
            label = HOLE_STATE_LABELS.get(key, key.replace('_', ' ').title())
            categories.append(QgsRendererCategory(key, symbol, label))
        fallback = QgsMarkerSymbol.createSimple(
            {'color': style['holeColors']['planned'], 'size': '9', 'size_unit': 'Pixel'}
        )
        categories.append(QgsRendererCategory(None, fallback, 'Other'))
        layer.setRenderer(QgsCategorizedSymbolRenderer('state', categories))
        labels = QgsPalLayerSettings()
        labels.fieldName = 'name'
        text = QgsTextFormat()
        text.setFont(QFont('Open Sans'))
        text.setSize(style['holeLabel']['size'])
        text.setSizeUnit(Qgis.RenderUnit.Pixels)
        text.setColor(QColor(style['holeLabel']['color']))
        halo = QgsTextBufferSettings()
        halo.setEnabled(True)
        # QGIS strokes centred on the glyph edge; MapLibre specifies outward halo radius.
        # See QgsTextRenderer::renderDeferredBuffer (QPen width / 2 extends outward).
        halo.setSize(2 * max(1.6, style['holeLabel']['size'] * 0.17))
        halo.setOpacity(1.0)
        halo.setFillBufferInterior(True)
        halo.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        halo.setSizeUnit(Qgis.RenderUnit.Pixels)
        halo.setColor(QColor(style['holeLabel']['haloColor']))
        text.setBuffer(halo)
        labels.setFormat(text)
        layer.setLabeling(QgsVectorLayerSimpleLabeling(labels))
        layer.setLabelsEnabled(True)
    elif category == 'managed_tracks' and layer.geometryType() == 1:
        track_styles = {**TRACK_TYPE_STYLES, **config.get('trackStyles', {})}
        root = QgsRuleBasedRenderer.Rule(None)
        for key, meta in track_styles.items():
            label = TRACK_TYPE_LABELS.get(key, key.replace('_', ' ').title())
            colour = meta.get('color', '#43946e')
            width = str(meta.get('width', 3))
            type_dashed = bool(meta.get('dashed') or key == 'walking_track')
            for stage, stage_label in TRACK_STAGE_LABELS.items():
                dashed = type_dashed or stage == 'proposed'
                symbol = QgsLineSymbol.createSimple(
                    {
                        'line_color': colour,
                        'line_style': 'dash' if dashed else 'solid',
                        'line_width': width,
                        'line_width_unit': 'Pixel',
                    }
                )
                rule = QgsRuleBasedRenderer.Rule(symbol)
                rule.setLabel(label + ' · ' + stage_label)
                rule.setFilterExpression(
                    "\"type\" = '{type}' AND coalesce(\"stage\", 'actual') = '{stage}'".format(
                        type=key.replace("'", "''"), stage=stage
                    )
                )
                root.appendChild(rule)
        fallback = QgsLineSymbol.createSimple(
            {
                'line_color': '#43946e',
                'line_style': 'solid',
                'line_width': '3',
                'line_width_unit': 'Pixel',
            }
        )
        else_rule = QgsRuleBasedRenderer.Rule(fallback)
        else_rule.setLabel('Other')
        else_rule.setIsElse(True)
        root.appendChild(else_rule)
        layer.setRenderer(QgsRuleBasedRenderer(root))
        labels = QgsPalLayerSettings()
        labels.fieldName = 'name'
        text = QgsTextFormat()
        text.setFont(QFont('Open Sans'))
        text.setSize(11)
        text.setSizeUnit(Qgis.RenderUnit.Pixels)
        text.setColor(QColor('#1f2a24'))
        halo = QgsTextBufferSettings()
        halo.setEnabled(True)
        halo.setSize(2.2)
        halo.setOpacity(1.0)
        halo.setFillBufferInterior(True)
        halo.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        halo.setSizeUnit(Qgis.RenderUnit.Pixels)
        halo.setColor(QColor('#ffffff'))
        text.setBuffer(halo)
        labels.setFormat(text)
        layer.setLabeling(QgsVectorLayerSimpleLabeling(labels))
        layer.setLabelsEnabled(True)
    elif category == 'disturbance' and layer.geometryType() == 2:
        opacity = style['fillOpacity']['disturbance']
        drill_site = _area_symbol(
            style['layers']['disturbance'], style['layers']['disturbanceOutline'], opacity
        )
        entries = [(DRILL_SITE_TYPES, DRILL_SITE_LABEL, drill_site)]
        for value, label, colour, outline in DISTURBANCE_TYPE_STYLES:
            entries.append(((value,), label, _area_symbol(colour, outline, opacity)))
        fallback = _area_symbol(
            style['layers']['disturbance'], style['layers']['disturbanceOutline'], opacity
        )
        layer.setRenderer(
            _area_rules(DISTURBANCE_TYPE_EXPRESSION, entries, ('Unspecified type', fallback))
        )
        layer.setLabelsEnabled(False)
    elif is_cloud_category(category):
        _style_cloud_layer(layer)
    elif category == REHAB_LAYER_ID and layer.geometryType() == 2:
        entries = [
            ((value,), label, _area_symbol(colour, colour, REHAB_FILL_OPACITY))
            for value, label, colour in REHAB_STATUS_STYLES
        ]
        # Maps falls back to the Pending colour for any unexpected status.
        pending_colour = next(c for v, _, c in REHAB_STATUS_STYLES if v == 'pending')
        fallback = _area_symbol(pending_colour, pending_colour, REHAB_FILL_OPACITY)
        layer.setRenderer(_area_rules(REHAB_STATUS_EXPRESSION, entries, ('Other', fallback)))
        layer.setLabelsEnabled(False)
    else:
        key = {
            'proposed_pad': 'proposedPad',
            'proposed_sump': 'proposedSump',
            'disturbance': 'disturbance',
        }.get(category)
        feature = feature_styles.get(category, {'color': '#6b7280'})
        colour = style['layers'][key] if key else feature['color']
        opacity = style['fillOpacity'][key] if key else 0.2
        outline = style['layers']['disturbanceOutline'] if category == 'disturbance' else colour
        dashed = category == 'proposed_pad' or feature.get('dashed', False)
        if layer.geometryType() == 2:
            fill = QColor(colour)
            fill.setAlphaF(opacity)
            rgba = ','.join(str(value) for value in fill.getRgb())
            symbol = QgsFillSymbol.createSimple(
                {
                    'color': rgba,
                    'outline_color': outline,
                    'outline_style': 'dash' if dashed else 'solid',
                    'outline_width': '1.5',
                    'outline_width_unit': 'Pixel',
                }
            )
        elif layer.geometryType() == 1:
            symbol = QgsLineSymbol.createSimple(
                {
                    'line_color': colour,
                    'line_style': 'dash' if dashed else 'solid',
                    'line_width': '2.5',
                    'line_width_unit': 'Pixel',
                }
            )
        else:
            size = '9' if category == 'marker' else '7'
            symbol = QgsMarkerSymbol.createSimple(
                {
                    'color': colour,
                    'outline_color': '#ffffff',
                    'outline_width': '1',
                    'outline_width_unit': 'Pixel',
                    'size': size,
                    'size_unit': 'Pixel',
                    'name': 'triangle' if category == 'hazard' else 'circle',
                }
            )
        layer.setRenderer(QgsSingleSymbolRenderer(symbol))
        if category in ('marker', 'annotation', 'hazard', 'boundary', 'work_area', 'other'):
            labels = QgsPalLayerSettings()
            labels.fieldName = 'name'
            text = QgsTextFormat()
            text.setFont(QFont('Open Sans'))
            text.setSize(11 if category == 'marker' else 10)
            text.setSizeUnit(Qgis.RenderUnit.Pixels)
            text.setColor(QColor('#1f2a24'))
            halo = QgsTextBufferSettings()
            halo.setEnabled(True)
            halo.setSize(2.2)
            halo.setOpacity(1.0)
            halo.setFillBufferInterior(True)
            halo.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            halo.setSizeUnit(Qgis.RenderUnit.Pixels)
            halo.setColor(QColor('#ffffff'))
            text.setBuffer(halo)
            labels.setFormat(text)
            layer.setLabeling(QgsVectorLayerSimpleLabeling(labels))
            layer.setLabelsEnabled(True)
        else:
            layer.setLabelsEnabled(False)
    layer.setCustomProperty('collar/style', json.dumps(config))
    layer.triggerRepaint()


def migrate_connected_categories(organisation=None, project=None):
    """Rewrite legacy clearing/rehab categories on connected layers to work_area."""
    for layer in connected_layers(organisation, project):
        category = layer.customProperty('collar/category')
        migrated = migrate_category(category)
        if migrated != category:
            layer.setCustomProperty('collar/category', migrated)
            source = layer.customProperty('collar/source', '')
            if isinstance(source, str) and 'kind=' + str(category) in source:
                layer.setCustomProperty(
                    'collar/source', source.replace('kind=' + str(category), 'kind=' + migrated, 1)
                )
            if layer.name().lower().startswith('clearing') or 'rehab' in layer.name().lower():
                geometry = layer.customProperty('collar/geometry')
                suffix = ' · ' + geometry if geometry and '·' in layer.name() else ''
                layer.setName('Work areas' + suffix)
            default_style(layer, stored(layer, 'style', {}))


def _ensure_named_subgroup(parent, name, organisation, project=None, **extra):
    nested = next(
        (
            item
            for item in parent.children()
            if hasattr(item, 'customProperty')
            and (
                item.customProperty('collar/subgroup') == name
                or item.customProperty('collar/group_name') == name
            )
        ),
        None,
    )
    if nested is None:
        # Prefer Maps category order: Drill holes, Disturbance, then Project layers.
        rank = {DRILL_HOLES_GROUP: 0, DISTURBANCE_GROUP: 1, PROJECT_LAYERS_GROUP: 2}
        position = next(
            (
                index
                for index, item in enumerate(parent.children())
                if hasattr(item, 'customProperty')
                and rank.get(item.customProperty('collar/subgroup'), 3) > rank.get(name, 3)
            ),
            len(parent.children()),
        )
        nested = parent.insertGroup(position, name)
        nested.setCustomProperty('collar/organisation', organisation)
        nested.setCustomProperty('collar/subgroup', name)
        if project is not None:
            nested.setCustomProperty('collar/project', project)
        for key, value in extra.items():
            nested.setCustomProperty('collar/' + key, value)
    return nested


def _cloud_folder_group(parent, name, category, organisation, project):
    """Group holding a cloud layer's KML folder layers, keyed by the cloud layer."""
    group = next(
        (
            item
            for item in parent.children()
            if hasattr(item, 'customProperty')
            and item.customProperty('collar/folder_group') == category
        ),
        None,
    )
    if group is None:
        group = parent.addGroup(name)
        group.setCustomProperty('collar/folder_group', category)
        group.setCustomProperty('collar/organisation', organisation)
        group.setCustomProperty('collar/project', project)
    return group


def _layer_tree_group(
    organisation,
    project,
    project_name=None,
    scope='project',
    group_name=None,
    category=None,
):
    root = QgsProject.instance().layerTreeRoot()
    if scope == 'organisation':
        global_root = next(
            (
                item
                for item in root.children()
                if hasattr(item, 'customProperty')
                and item.customProperty('collar/global_root')
                and item.customProperty('collar/organisation') == organisation
            ),
            None,
        )
        if global_root is None:
            global_root = root.insertGroup(0, GLOBAL_LAYERS_GROUP)
            global_root.setCustomProperty('collar/organisation', organisation)
            global_root.setCustomProperty('collar/global_root', True)
        if group_name:
            return _ensure_named_subgroup(
                global_root,
                group_name,
                organisation,
                global_root=True,
                group_name=group_name,
            )
        return global_root
    group = next(
        (
            item
            for item in root.children()
            if hasattr(item, 'customProperty')
            and item.customProperty('collar/project') == project
            and item.customProperty('collar/organisation') == organisation
            and not item.customProperty('collar/global_root', False)
            and not item.customProperty('collar/subgroup', False)
        ),
        None,
    )
    if group is None:
        group = root.insertGroup(0, 'Collar · ' + (project_name or project))
        group.setCustomProperty('collar/project', project)
        group.setCustomProperty('collar/organisation', organisation)
    subgroup = project_tree_subgroup(category, scope) if category else None
    if subgroup:
        return _ensure_named_subgroup(group, subgroup, organisation, project)
    return group


def create_layer(
    name,
    geometry_type,
    features,
    organisation,
    project,
    category,
    editable,
    project_name=None,
    style=None,
    scope='project',
    group_name=None,
    folder=None,
    folder_group=None,
    cloud_spec=None,
):
    layer = QgsVectorLayer(geometry_type + '?crs=EPSG:4326', name, 'memory')
    layer.dataProvider().addAttributes([QgsField(n, t) for n, t in FIELDS])
    layer.updateFields()
    extras = {}
    reserved = {n for n, _ in FIELDS} | {'fid'}
    for item in features:
        for key, value in item.get('properties', {}).items():
            if (
                key not in reserved
                and len(key) <= 60
                and key.isidentifier()
                and len(extras) < 100
                and isinstance(value, (str, int, float, bool))
            ):
                extras[key] = (
                    QVariant.Bool
                    if isinstance(value, bool)
                    else QVariant.Double
                    if isinstance(value, (int, float))
                    else QVariant.String
                )
    layer.dataProvider().addAttributes([QgsField(n, t) for n, t in extras.items()])
    layer.updateFields()
    add_features(layer, features, category)
    root = Path(QgsApplication.qgisSettingsDirPath()) / 'collar'
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    directory = (
        root
        / hashlib.sha256(organisation.encode()).hexdigest()
        / hashlib.sha256(project.encode()).hexdigest()
    )
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = directory / (str(uuid.uuid4()) + '.gpkg')
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = 'GPKG'
    options.layerName = 'features'
    result = QgsVectorFileWriter.writeAsVectorFormatV3(
        layer, str(path), QgsProject.instance().transformContext(), options
    )
    if result[0] != QgsVectorFileWriter.WriterError.NoError:
        raise ValueError('Could not create a persistent QGIS working copy')
    os.chmod(path, 0o600)
    layer = QgsVectorLayer(str(path) + '|layername=features', name, 'ogr')
    if not layer.isValid():
        raise ValueError('Could not open the local working copy')
    category = migrate_category(category)
    scope = 'organisation' if scope == 'organisation' else 'project'
    for key, value in [
        ('managed', True),
        ('organisation', organisation),
        ('project', project),
        ('category', category),
        ('geometry', geometry_type),
        ('scope', scope),
    ]:
        layer.setCustomProperty('collar/' + key, value)
    if group_name:
        layer.setCustomProperty('collar/group_name', group_name)
    if folder is not None:
        # Folder-aware cloud layer: one layer per KML folder and shape.
        layer.setCustomProperty('collar/cloud_layout', 2)
        layer.setCustomProperty('collar/folder', folder)
    layer.setCustomProperty('collar/baseline', json.dumps(snapshot(layer)))
    defaults = [('client_key', 'uuid()'), ('kind', "'" + category + "'"), ('editable', 'true')]
    if category == 'managed_tracks':
        defaults.extend(
            [
                ('type', "'access_track'"),
                ('stage', "'actual'"),
                ('status', "'published'"),
            ]
        )
    for field, expression in defaults:
        layer.setDefaultValueDefinition(
            layer.fields().indexFromName(field), QgsDefaultValue(expression)
        )
    form = layer.editFormConfig()
    editable_fields = {'name', 'notes'}
    if category == 'managed_tracks':
        editable_fields.update({'type', 'stage', 'status', 'widthM'})
        for field_name, options in [
            ('type', list(TRACK_TYPE_LABELS.items())),
            ('stage', list(TRACK_STAGE_LABELS.items())),
            ('status', list(TRACK_STATUS_LABELS.items())),
        ]:
            index = layer.fields().indexFromName(field_name)
            if index >= 0:
                layer.setEditorWidgetSetup(index, _value_map_setup(options))
    elif category not in READ_ONLY_OPERATIONAL_IDS:
        editable_fields.add('kind')
    for index, field in enumerate(layer.fields()):
        form.setReadOnly(index, field.name() not in editable_fields)
    layer.setEditFormConfig(form)
    layer.setReadOnly(not editable)
    if cloud_spec is not None:
        set_cloud_style(layer, cloud_spec)
    default_style(layer, style)
    root = QgsProject.instance().layerTreeRoot()
    group = _layer_tree_group(
        organisation,
        project,
        project_name=project_name,
        scope=scope,
        group_name=group_name if scope == 'organisation' else None,
        category=category,
    )
    if folder_group:
        group = _cloud_folder_group(group, folder_group, category, organisation, project)
    QgsProject.instance().addMapLayer(layer, False)
    # Within Disturbance: proposed pads/sumps, actual, then Rehabilitation (Maps order).
    rank = OPERATIONAL_RANK
    last = max(rank.values()) + 1
    position = next(
        (
            index
            for index, node in enumerate(group.children())
            if hasattr(node, 'layer')
            and node.layer()
            and rank.get(node.layer().customProperty('collar/category'), last)
            > rank.get(category, last)
        ),
        len(group.children()),
    )
    group.insertLayer(position, layer)
    if root.hasCustomLayerOrder():
        order = [item for item in root.customLayerOrder() if item.id() != layer.id()]
        first_basemap = next(
            (
                i
                for i, item in enumerate(order)
                if item.customProperty('collar/basemap')
                or (
                    item.customProperty('collar/organisation') == organisation
                    and item.customProperty('collar/project') == project
                    and rank.get(item.customProperty('collar/category'), last)
                    > rank.get(category, last)
                )
            ),
            len(order),
        )
        order.insert(first_basemap, layer)
        root.setCustomLayerOrder(order)
    return layer


def replace(layer, features):
    if dirty(layer):
        raise ValueError('Local edits are pending. Sync or review them before refreshing.')
    readonly = layer.readOnly()
    if layer.isEditable():
        layer.rollBack()
    layer.setReadOnly(False)
    provider = layer.dataProvider()
    if provider is None:
        layer.setReadOnly(readonly)
        raise ValueError('Could not refresh the local working copy')
    entered = bool(hasattr(provider, 'enterUpdateMode') and provider.enterUpdateMode())
    try:
        existing = [item.id() for item in layer.getFeatures()]
        truncated = bool(existing and hasattr(provider, 'truncate') and provider.truncate())
        if existing and not truncated and not provider.deleteFeatures(existing):
            detail = _provider_error(layer)
            raise ValueError(
                'Could not refresh the local working copy' + (' (' + detail + ')' if detail else '')
            )
        if existing and not entered:
            layer.reload()
        add_features(layer, features, layer.customProperty('collar/category'), editing=False)
        layer.updateExtents()
    except Exception:
        if layer.isEditable():
            layer.rollBack()
        raise
    finally:
        if entered:
            provider.leaveUpdateMode()
        layer.setReadOnly(readonly)
    layer.reload()
    layer.setCustomProperty('collar/baseline', json.dumps(snapshot(layer)))
    layer.triggerRepaint()


def apply_results(layer, submitted, results):
    baseline = acknowledge(stored(layer, 'baseline', {}), submitted, results)
    # Preserve local edits made after the submitted snapshot while assigning server IDs.
    changes = {}
    id_index, revision_index = (
        layer.fields().indexFromName('id'),
        layer.fields().indexFromName('revision'),
    )
    for feature in layer.getFeatures():
        row = baseline.get(feature['client_key'])
        if row:
            changes[feature.id()] = {id_index: row['id'], revision_index: row['revision']}
    if changes and not layer.dataProvider().changeAttributeValues(changes):
        raise ValueError(
            'Server changes saved; local IDs could not be updated. Retry sync to recover.'
        )
    layer.setCustomProperty('collar/baseline', json.dumps(baseline))
    layer.triggerRepaint()


def export_vector(source, category):
    if not isinstance(source, QgsVectorLayer) or not source.crs().isValid():
        raise ValueError('Select a vector layer with a valid CRS')
    if source.featureCount() > 5000:
        raise ValueError('Publish up to 5,000 features at a time')
    transform = QgsCoordinateTransform(
        source.crs(), QgsCoordinateReferenceSystem('EPSG:4326'), QgsProject.instance()
    )
    features = []
    track = category == 'managed_tracks'
    for feature in source.getFeatures():
        geometry = QgsGeometry(feature.geometry())
        if geometry.isEmpty() or not geometry.isGeosValid():
            raise ValueError('Fix empty or invalid geometries before publishing')
        geometry.transform(transform)
        value = json.loads(geometry.asJson(15))
        allowed = (
            ['LineString', 'MultiLineString']
            if track
            else ['Point', 'LineString', 'Polygon', 'MultiPolygon']
        )
        if value['type'] not in allowed:
            raise ValueError(
                'Tracks require line geometry'
                if track
                else 'Convert multipart points or geometry collections to supported geometry first'
            )
        properties = {'kind': category, 'editable': True}
        for name in ['name', 'notes', 'type', 'stage', 'status', 'widthM']:
            if source.fields().indexFromName(name) < 0:
                continue
            raw = feature[name]
            if raw is None or str(raw) == 'NULL':
                properties[name] = None
            elif name == 'widthM':
                try:
                    properties[name] = float(raw)
                except (TypeError, ValueError):
                    properties[name] = None
            else:
                properties[name] = str(raw)
        if track:
            properties.setdefault('type', 'access_track')
            properties.setdefault('stage', 'actual')
            properties.setdefault('status', 'published')
            if not properties.get('name'):
                raise ValueError('Give every track a name before publishing')
        features.append(
            {
                'type': 'Feature',
                'id': str(uuid.uuid4()),
                'geometry': value,
                'properties': properties,
            }
        )
    if not features:
        raise ValueError('The selected layer is empty')
    return features


def archive_combined_layer(layer):
    """Keep original data and user styling, but stop treating the old view as live."""
    if (
        layer.customProperty('collar/category') != 'operational'
        or not layer.readOnly()
        or dirty(layer)
    ):
        return False
    return _archive(layer, 'Previous combined layers')


def archive_legacy_cloud_layer(layer):
    """Retire a cloud layer loaded before folder support once its folder-aware layers are installed."""
    category = layer.customProperty('collar/category')
    if (
        not isinstance(category, str)
        or not category.startswith('cloud:')
        or layer.customProperty('collar/cloud_layout') is not None
        or dirty(layer)
    ):
        return False
    return _archive(layer, 'Previous cloud layers')


def _archive(layer, title):
    node = QgsProject.instance().layerTreeRoot().findLayer(layer.id())
    if node is None:
        return False
    parent = node.parent()
    archive = next(
        (
            child
            for child in parent.children()
            if hasattr(child, 'addChildNode') and child.name() == title
        ),
        None,
    )
    if archive is None:
        archive = parent.addGroup(title)
    copy = node.clone()
    copy.setItemVisibilityChecked(False)
    archive.addChildNode(copy)
    parent.removeChildNode(node)
    archive.setExpanded(False)
    archive.setItemVisibilityChecked(False)
    layer.setCustomProperty('collar/legacy_archived', True)
    return True
