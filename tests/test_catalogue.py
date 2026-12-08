import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collar_qgis.catalogue import (
    OPERATIONAL_LAYERS,
    REHAB_LAYER_ID,
    REHAB_STATUSES,
    discovery_display_name,
    is_global_layer,
    is_project_cloud_layer,
    layer_features,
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
