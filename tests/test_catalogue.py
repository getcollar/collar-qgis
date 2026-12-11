import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collar_qgis.catalogue import (
    CLOUD_STYLE_DEFAULTS,
    OPERATIONAL_LAYERS,
    REHAB_LAYER_ID,
    REHAB_STATUSES,
    canonical_features,
    cloud_folder_layer_name,
    cloud_layer_features,
    cloud_layer_groups,
    cloud_style,
    discovery_display_name,
    is_cloud_category,
    is_global_layer,
    is_project_cloud_layer,
    layer_features,
    normalise_collections,
    ordered_discovery_layers,
    project_tree_subgroup,
    separated_specs,
)

POLYGON = {
    'type': 'Polygon',
    'coordinates': [[[121, -30], [121.01, -30], [121.01, -30.01], [121, -30]]],
}


class CatalogueTests(unittest.TestCase):
    def test_same_geometry_is_partitioned_by_purpose_and_rigs_are_excluded(self):
        features = [
            {
                'id': kind,
                'geometry': POLYGON,
                'properties': {'entity_type': kind, 'rigCode': 'RC01'},
            }
            for kind in ['proposed_pad', 'proposed_sump', 'disturbance', 'rig']
        ]
        for spec in OPERATIONAL_LAYERS[1:]:
            rows = layer_features(spec, features)
            self.assertEqual([row['id'] for row in rows], [spec['entityType']])
            self.assertEqual(rows[0]['geometry']['type'], 'MultiPolygon')
            self.assertNotIn('rigCode', rows[0]['properties'])
        self.assertEqual(features[0]['geometry']['type'], 'Polygon')
        self.assertEqual(features[0]['properties']['rigCode'], 'RC01')

    def test_legacy_sources_expand_into_four_stable_identities(self):
        specs = separated_specs(
            {'id': 'operational', 'source': '/api/v1/qgis/projects/p/operational'}
        )
        self.assertEqual(
            [item['id'] for item in specs],
            ['holes', 'proposed_pad', 'proposed_sump', 'disturbance'],
        )
        self.assertTrue(all(not item['editable'] for item in specs))
        self.assertTrue(specs[1]['source'].endswith('?layer=proposed_pad'))
        spec = {'id': 'access_track', 'source': '/features'}
        self.assertEqual(separated_specs(spec), [spec])

    def test_user_reference_attributes_are_not_removed_as_operational_data(self):
        feature = {
            'id': 'custom',
            'geometry': POLYGON,
            'properties': {'rigCode': 'custom reference value'},
        }
        self.assertEqual(layer_features({'id': 'cloud:custom'}, [feature]), [feature])

    def test_global_layers_are_labelled_and_ordered_after_project_layers(self):
        layers = [
            {'id': 'cloud:g2', 'name': 'Tenements', 'scope': 'organisation', 'groupName': 'Legal'},
            {'id': 'holes', 'name': 'Drillholes', 'editable': False},
            {'id': 'managed_tracks', 'name': 'Tracks', 'editable': True},
            {'id': 'cloud:p1', 'name': 'Pads', 'scope': 'project'},
            {
                'id': 'disturbance',
                'name': 'Recorded disturbance',
                'editable': False,
                'source': '/api/v1/qgis/projects/p/operational?layer=disturbance',
            },
            {
                'id': 'cloud:g1',
                'name': 'Main roads',
                'scope': 'organisation',
                'groupName': 'Infrastructure',
            },
        ]
        ordered = ordered_discovery_layers(layers)
        self.assertEqual(
            [row['id'] for row in ordered],
            [
                'holes',
                'disturbance',
                'rehab',
                'managed_tracks',
                'cloud:p1',
                'cloud:g1',
                'cloud:g2',
            ],
        )
        self.assertTrue(is_global_layer(ordered[5]))
        self.assertTrue(is_project_cloud_layer(ordered[4]))
        self.assertEqual(
            discovery_display_name(ordered[5]),
            'Global layers · Infrastructure · Main roads',
        )
        self.assertEqual(discovery_display_name(ordered[4]), 'Project layers · Pads')
        self.assertEqual(discovery_display_name(ordered[0]), 'Drill holes')
        self.assertEqual(
            discovery_display_name(ordered[1]),
            'Disturbance · Actual disturbance',
        )
        self.assertEqual(discovery_display_name(ordered[2]), 'Disturbance · Rehabilitation')
        self.assertEqual(
            discovery_display_name({'id': 'marker', 'name': 'Markers / pegs'}), 'Markers / POIs'
        )
        self.assertEqual(project_tree_subgroup('holes'), 'Drill holes')
        self.assertEqual(project_tree_subgroup('proposed_pad'), 'Disturbance')
        self.assertEqual(project_tree_subgroup('cloud:p1'), 'Project layers')
        self.assertIsNone(project_tree_subgroup('managed_tracks'))
        self.assertIsNone(project_tree_subgroup('cloud:g1', 'organisation'))

    def test_rehabilitation_view_is_derived_from_actual_disturbance(self):
        source = '/api/v1/qgis/projects/p/operational?layer=disturbance'
        ordered = ordered_discovery_layers(
            [
                {'id': 'disturbance', 'name': 'Actual disturbance', 'source': source},
                {'id': 'proposed_pad', 'name': 'Proposed pads', 'source': '/pads'},
            ]
        )
        self.assertEqual([row['id'] for row in ordered], ['proposed_pad', 'disturbance', 'rehab'])
        rehab = ordered[2]
        self.assertEqual(rehab['source'], source)
        self.assertFalse(rehab['editable'])
        self.assertEqual(rehab['entityType'], 'disturbance')
        self.assertEqual(rehab['geometry'], 'MultiPolygon')
        self.assertEqual(discovery_display_name(rehab), 'Disturbance · Rehabilitation')
        self.assertEqual(project_tree_subgroup(REHAB_LAYER_ID), 'Disturbance')
        # Without actual disturbance there is nothing to derive.
        self.assertEqual(
            [row['id'] for row in ordered_discovery_layers([{'id': 'holes', 'source': '/h'}])],
            ['holes'],
        )
        # A server-provided Rehabilitation entry is used as-is, never duplicated.
        server = {'id': 'rehab', 'name': 'Rehab', 'source': '/r', 'editable': False}
        ordered = ordered_discovery_layers([{'id': 'disturbance', 'source': source}, server])
        self.assertEqual([row['id'] for row in ordered], ['disturbance', 'rehab'])
        self.assertIs(ordered[1], server)

    def test_rehabilitation_keeps_only_footprints_with_a_rehab_status(self):
        features = [
            {
                'id': status,
                'geometry': POLYGON,
                'properties': {
                    'entity_type': 'disturbance',
                    'disturbanceType': 'access_track',
                    'rehabStatus': status,
                },
            }
            for status in [*REHAB_STATUSES, 'not_required', None]
        ]
        features.append(
            {
                'id': 'pad',
                'geometry': POLYGON,
                'properties': {'entity_type': 'proposed_pad', 'rehabStatus': 'pending'},
            }
        )
        spec = {'id': REHAB_LAYER_ID, 'entityType': 'disturbance', 'geometry': 'MultiPolygon'}
        rows = layer_features(spec, features)
        self.assertEqual([row['id'] for row in rows], list(REHAB_STATUSES))
        self.assertTrue(all(row['geometry']['type'] == 'MultiPolygon' for row in rows))
        # Actual disturbance itself keeps every footprint, including drill sites.
        actual = layer_features(
            {'id': 'disturbance', 'entityType': 'disturbance', 'geometry': 'MultiPolygon'},
            features,
        )
        self.assertEqual(len(actual), len(REHAB_STATUSES) + 2)


def kml(folder, geometry, name='x', identifier=None):
    properties = {'name': name}
    if folder is not None:
        properties['collarFolder'] = folder
    feature = {'type': 'Feature', 'properties': properties, 'geometry': geometry}
    if identifier:
        feature['id'] = identifier
    return feature


LINE_A = {'type': 'LineString', 'coordinates': [[121, -30], [121.01, -30.01]]}
LINE_B = {'type': 'LineString', 'coordinates': [[121.02, -30], [121.03, -30.01]]}


class KmlFolderTests(unittest.TestCase):
    def test_multi_part_tracks_become_drawable_multilines(self):
        track = kml(
            'Stage 1',
            {'type': 'GeometryCollection', 'geometries': [LINE_A, LINE_B]},
            identifier='t1',
        )
        [normal] = normalise_collections([track])
        self.assertEqual(normal['geometry']['type'], 'MultiLineString')
        self.assertEqual(len(normal['geometry']['coordinates']), 2)
        self.assertEqual(normal['properties']['collarFolder'], 'Stage 1')
        self.assertEqual(track['geometry']['type'], 'GeometryCollection')

    def test_mixed_collections_split_by_shape_and_keep_one_identity(self):
        mixed = kml(
            None,
            {
                'type': 'GeometryCollection',
                'geometries': [
                    {'type': 'Point', 'coordinates': [121, -30]},
                    {'type': 'GeometryCollection', 'geometries': [LINE_A]},
                    {'type': 'GeometryCollection', 'geometries': []},
                ],
            },
            identifier='m1',
        )
        parts = normalise_collections([mixed, kml(None, {'type': 'GeometryCollection'})])
        self.assertEqual([part['geometry']['type'] for part in parts], ['Point', 'LineString'])
        self.assertEqual([part.get('id') for part in parts], ['m1', None])

    def test_canonical_types_share_one_layer_per_folder_and_shape(self):
        features = [
            kml('Stage 1', {'type': 'Point', 'coordinates': [121, -30]}),
            kml('Stage 1', {'type': 'MultiPoint', 'coordinates': [[121, -30], [122, -30]]}),
            kml('Stage 1', LINE_A),
            kml('Stage 1', {'type': 'GeometryCollection', 'geometries': [LINE_A, LINE_B]}),
            kml('Stage 2', POLYGON),
            kml(None, LINE_B),
        ]
        self.assertTrue(
            all(f['geometry']['type'] != 'MultiPoint' for f in canonical_features(features))
        )
        groups = cloud_layer_groups(features)
        self.assertEqual(
            {key: len(values) for key, values in groups.items()},
            {
                ('Stage 1', 'Point'): 3,
                ('Stage 1', 'MultiLineString'): 2,
                ('Stage 2', 'MultiPolygon'): 1,
                ('', 'MultiLineString'): 1,
            },
        )
        self.assertEqual(list(groups)[0], ('Stage 1', 'Point'))
        self.assertEqual(len(cloud_layer_features(features, 'Stage 2', 'MultiPolygon')), 1)
        self.assertEqual(cloud_layer_features(features, 'Stage 3', 'Point'), [])
        self.assertEqual(
            cloud_folder_layer_name('Stage 1', 'MultiLineString', 2), 'Stage 1 · Lines'
        )
        self.assertEqual(cloud_folder_layer_name('Stage 2', 'MultiPolygon', 1), 'Stage 2')
        self.assertEqual(cloud_folder_layer_name('', 'Point', 1), 'Not in a folder')

    def test_cloud_categories_cover_project_and_global_layers(self):
        self.assertTrue(is_cloud_category('cloud:abc'))
        self.assertFalse(is_cloud_category('holes'))
        self.assertFalse(is_cloud_category(None))

    def test_cloud_style_matches_maps_defaults_and_validates(self):
        self.assertEqual(cloud_style(None), CLOUD_STYLE_DEFAULTS)
        self.assertEqual(cloud_style({'color': 'yellow'})['color'], '#7c3aed')
        style = cloud_style(
            {
                'color': '#FACC15',
                'fillOpacity': 0.3,
                'lineWidth': 40,
                'pointRadius': True,
                'labelField': 'Name',
            },
            0.8,
        )
        self.assertEqual(style['color'], '#facc15')
        self.assertEqual(style['fillOpacity'], 0.3)
        self.assertEqual(style['lineWidth'], 12)
        self.assertEqual(style['pointRadius'], 4.0)
        self.assertEqual(style['labelField'], 'Name')
        self.assertEqual(style['opacity'], 0.8)
        # A stored style round-trips, including its opacity.
        self.assertEqual(cloud_style(style), style)
        self.assertEqual(cloud_style({'opacity': 2})['opacity'], 1)
