import unittest

from collar_qgis.esri_coverage import (
    DEFAULT_ZMAX,
    MAX_ZOOM,
    PROBE_FLOOR,
    TILES,
    best_zoom,
    clamp_zmax,
    probe_keys,
    sample_points,
    tile_for,
    view_zoom,
)

KALGOORLIE = (121.46, -30.76, 121.48, -30.74)


def answers(points, deepest):
    return {key: key[0] <= deepest for key in probe_keys(points)}


class EsriCoverageTest(unittest.TestCase):
    def test_tiles_are_fixed_esri_urls_without_placeholders(self):
        self.assertTrue(TILES.startswith('https://app.getcollar.io/api/maps/tiles/esri/satellite/'))
        self.assertNotIn('arcgisonline.com', TILES)
        self.assertNotIn('token=', TILES)

    def test_tile_for_matches_web_mercator(self):
        self.assertEqual(tile_for(0, 0, 1), (1, 1))
        self.assertEqual(tile_for(121.47, -30.75, 16), (54880, 38655))
        self.assertEqual(tile_for(-180, 89.9, 3), (0, 0))
        self.assertEqual(tile_for(180, -89.9, 3), (7, 7))

    def test_samples_centre_and_inner_points(self):
        points = sample_points(*KALGOORLIE)
        self.assertEqual(len(points), 5)
        self.assertAlmostEqual(points[0][0], 121.47)
        for lon, lat in points:
            self.assertTrue(121.46 <= lon <= 121.48 and -30.76 <= lat <= -30.74)

    def test_probe_keys_cover_levels_above_floor_once(self):
        keys = probe_keys(sample_points(*KALGOORLIE))
        self.assertEqual({key[0] for key in keys}, set(range(PROBE_FLOOR + 1, MAX_ZOOM + 1)))
        self.assertEqual(len(keys), len(set(keys)))
        # A tiny area collapses to one tile per level.
        self.assertEqual(len(probe_keys(sample_points(121.47, -30.75, 121.47, -30.75))), 3)

    def test_best_zoom_is_deepest_level_every_sample_has(self):
        points = sample_points(*KALGOORLIE)
        self.assertEqual(best_zoom(points, answers(points, 19)), 19)
        self.assertEqual(best_zoom(points, answers(points, 17)), 17)
        self.assertEqual(best_zoom(points, answers(points, 12)), PROBE_FLOOR)
        results = answers(points, 19)
        lon, lat = points[3]
        results[(18,) + tile_for(lon, lat, 18)] = False
        results[(19,) + tile_for(lon, lat, 19)] = False
        self.assertEqual(best_zoom(points, results), 17)

    def test_unanswered_levels_are_not_trusted(self):
        points = sample_points(*KALGOORLIE)
        self.assertIsNone(best_zoom(points, {}))
        self.assertIsNone(best_zoom(points, dict.fromkeys(probe_keys(points))))
        results = answers(points, 19)
        results[(19,) + tile_for(*points[0], 19)] = None
        self.assertEqual(best_zoom(points, results), 18)

    def test_clamp_zmax(self):
        self.assertEqual(clamp_zmax(None), DEFAULT_ZMAX)
        self.assertEqual(clamp_zmax('bad'), DEFAULT_ZMAX)
        self.assertEqual(clamp_zmax(25), MAX_ZOOM)
        self.assertEqual(clamp_zmax(3), PROBE_FLOOR)
        self.assertEqual(clamp_zmax('18'), 18)

    def test_view_zoom(self):
        self.assertAlmostEqual(view_zoom(156543.03392804097), 0)
        self.assertAlmostEqual(view_zoom(156543.03392804097 / 2**16), 16)


if __name__ == '__main__':
    unittest.main()
