import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from collar_qgis.catalogue import EDITABLE_KIND_IDS, EDITABLE_KINDS, migrate_category
from collar_qgis.geo_scope import (
    DEFAULT_BUFFER_KM,
    PROVIDER_LABELS,
    SCOPE_BOUNDS,
    SCOPE_LABELS,
    buffer_bounds,
    clamp_buffer_km,
    resolve_provider_id,
    resolve_scope_id,
    zmin_for_span_degrees,
)
from collar_qgis.http_messages import GET_TIMEOUT_MS, WRITE_TIMEOUT_MS, format_http_error


class BasemapScopeTests(unittest.TestCase):
    def test_buffer_clamps_to_safe_range(self):
        self.assertEqual(clamp_buffer_km(50), 50)
        self.assertEqual(clamp_buffer_km(1), 5)
        self.assertEqual(clamp_buffer_km(9999), 500)
        self.assertEqual(clamp_buffer_km('nope', DEFAULT_BUFFER_KM), DEFAULT_BUFFER_KM)

    def test_provider_and_scope_resolution(self):
        self.assertEqual(resolve_provider_id('esri_world_imagery'), 'esri_imagery')
        self.assertEqual(resolve_provider_id('osm'), 'osm')
        self.assertEqual(resolve_provider_id('unknown'), 'esri_imagery')
        self.assertEqual(resolve_scope_id('wa'), 'wa')
        self.assertEqual(resolve_scope_id('mars'), 'project')
        self.assertEqual(
            {item[0] for item in PROVIDER_LABELS}, {'esri_imagery', 'esri_topo', 'osm'}
        )
        self.assertEqual([item[0] for item in SCOPE_LABELS][0], 'project')
        self.assertIn('wa', SCOPE_BOUNDS)

    def test_zmin_rises_for_smaller_extents(self):
        australia = zmin_for_span_degrees(41.5)
        state = zmin_for_span_degrees(10)
        local = zmin_for_span_degrees(1)
        self.assertGreaterEqual(state, australia)
        self.assertGreaterEqual(local, state)
        self.assertLessEqual(local, 10)

    def test_project_buffer_math_expands_in_all_directions(self):
        west, south, east, north = buffer_bounds(121.0, -31.0, 121.2, -30.8, 50)
        self.assertLess(west, 121.0)
        self.assertGreater(east, 121.2)
        self.assertLess(south, -31.0)
        self.assertGreater(north, -30.8)
        mid_lat = (-31.0 + -30.8) / 2.0
        expected_lat = 50 / 111.32
        expected_lon = 50 / (111.32 * max(0.2, abs(math.cos(mid_lat * math.pi / 180.0))))
        self.assertAlmostEqual(north - -30.8, expected_lat, places=5)
        self.assertAlmostEqual(121.0 - west, expected_lon, places=5)


class LayerKindTests(unittest.TestCase):
    def test_editable_kinds_match_current_server_contract(self):
        self.assertEqual(
            EDITABLE_KIND_IDS,
            [
                'managed_tracks',
                'work_area',
                'boundary',
                'hazard',
                'annotation',
                'marker',
                'other',
            ],
        )
        self.assertEqual(dict(EDITABLE_KINDS)['marker'], 'Markers / POIs')
        self.assertNotIn('clearing', EDITABLE_KIND_IDS)

    def test_legacy_categories_migrate_to_work_area(self):
        self.assertEqual(migrate_category('clearing'), 'work_area')
        self.assertEqual(migrate_category('rehab_area'), 'work_area')
        self.assertEqual(migrate_category('pad_boundary'), 'work_area')
        self.assertEqual(migrate_category('hazard'), 'hazard')
        self.assertEqual(migrate_category('marker'), 'marker')


class NetworkMessageTests(unittest.TestCase):
    def test_timeouts_and_413_copy(self):
        self.assertGreaterEqual(GET_TIMEOUT_MS, 90_000)
        self.assertLessEqual(WRITE_TIMEOUT_MS, GET_TIMEOUT_MS)
        self.assertIn('too large', format_http_error(413, 'Request rejected').lower())
        self.assertIn('Session expired', format_http_error(401, 'nope'))
        self.assertEqual(format_http_error(400, 'Bad kind'), 'Bad kind')


if __name__ == '__main__':
    unittest.main()
