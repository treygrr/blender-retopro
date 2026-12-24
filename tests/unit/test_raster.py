# SPDX-License-Identifier: GPL-3.0-or-later
"""core/raster.py: texel ownership, interpolation, dilation and overlap counting."""
import unittest

import numpy as np

import assets

raster = assets.core_module('raster')
SQUARE = np.array([[(0, 0), (1, 0), (1, 1)], [(0, 0), (1, 1), (0, 1)]], np.float64)


class Raster(unittest.TestCase):
    def test_square_covers_every_texel_once(self):
        for width, height in ((8, 8), (16, 5), (1, 1)):
            texel, tri, bary = raster.rasterize(SQUARE, width, height)
            np.testing.assert_array_equal(np.sort(texel), np.arange(width * height))
            self.assertEqual(tri.shape, texel.shape)
            np.testing.assert_allclose(bary.sum(1), 1)
            self.assertGreaterEqual(bary.min(), -1e-5)

    def test_interpolated_uv_is_the_texel_centre(self):
        width, height = 32, 20
        uv = np.array([[(.1, .15), (.93, .2), (.4, .88)]])
        texel, tri, bary = raster.rasterize(uv, width, height)
        got = raster.lerp(uv, tri, bary)
        wanted = np.stack([(texel % width + .5) / width, (texel // width + .5) / height], 1)     # row 0 is v = 0
        np.testing.assert_allclose(got, wanted, atol=1e-9)
        area = np.linalg.det(uv[0, 1:] - uv[0, 0]) / 2 * width * height
        self.assertAlmostEqual(len(texel) / area, 1, delta=.1)

    def test_winding_does_not_matter(self):
        a = raster.rasterize(SQUARE * .5 + .2, 16, 16)[0]
        b = raster.rasterize((SQUARE * .5 + .2)[:, ::-1], 16, 16)[0]
        np.testing.assert_array_equal(np.sort(a), np.sort(b))

    def test_parts_outside_and_degenerate_triangles_are_ignored(self):
        texel = raster.rasterize(np.array([[(-1, -1), (3, -1), (-1, 3)], [(.5, .5), (.5, .5), (.5, .5)]]), 8, 8)[0]
        np.testing.assert_array_equal(np.sort(texel), np.arange(64))
        for uv in (np.array([[(2, 2), (3, 2), (2, 3)]]), np.empty((0, 3, 2)), np.full((1, 3, 2), .5)):
            texel, tri, bary = raster.rasterize(uv, 8, 8)
            self.assertEqual((len(texel), len(tri), bary.shape), (0, 0, (0, 3)))

    def test_normalize(self):
        np.testing.assert_allclose(raster.normalize(np.array([(3., 4, 0), (0, 0, 0)])), [(.6, .8, 0), (0, 0, 0)])

    def test_dilate(self):
        for channels in ((), (3,)):
            mask = np.zeros((9, 9), bool)
            mask[4, 4] = True
            image = np.zeros((9, 9) + channels, np.float32)
            image[4, 4] = 2
            raster.dilate(image, mask, 2)
            wanted = np.zeros((9, 9))
            wanted[2:7, 2:7] = 2               # diagonal neighbours count
            np.testing.assert_allclose(image if not channels else image[..., 1], wanted)

    def test_dilate_keeps_known_texels_and_stops_at_the_border(self):
        rng = np.random.default_rng(1)
        image, mask = rng.random((6, 7)).astype(np.float32), rng.random((6, 7)) < .3
        before = image.copy()
        raster.dilate(image, mask, 50)
        np.testing.assert_array_equal(image[mask], before[mask])
        self.assertGreaterEqual(image.min(), before[mask].min() - 1e-6)
        self.assertLessEqual(image.max(), before[mask].max() + 1e-6)
        same = before.copy()
        raster.dilate(same, mask, 0)
        np.testing.assert_array_equal(same, before)

    def test_coverage_count(self):
        count = raster.coverage_count(SQUARE, 16)
        self.assertEqual((count.shape, count.dtype), ((16, 16), np.int32))
        self.assertEqual(count.max(), 1)       # the shared diagonal runs through texel centres and is no overlap
        self.assertGreaterEqual(int(count.sum()), 256 - 16)
        twice = raster.coverage_count(np.concatenate([SQUARE, SQUARE * .5]), 16)
        self.assertEqual(twice[:8, :8].max(), 2)
        self.assertEqual(twice[8:].max(), 1)
        self.assertEqual(twice[:, 8:].max(), 1)


if __name__ == '__main__':
    unittest.main()
