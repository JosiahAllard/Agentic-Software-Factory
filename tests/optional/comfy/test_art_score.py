"""optional/comfy/art_score.py: the PNG reader and writer, the numbers, their bands and places
from rubric.json, and the pages of both forms.

usage: python -m unittest tests.optional.comfy.test_art_score -v
"""
import hashlib
import io
import json
import os
import shutil
import struct
import sys
import tempfile
import unittest
import zlib
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CODE = os.path.join(HERE, '..', '..', '..', 'optional', 'comfy')
sys.path.insert(0, CODE)
import art_score as A  # noqa: E402


def chunk(kind, body):
    return struct.pack('>I', len(body)) + kind + body + struct.pack('>I', zlib.crc32(kind + body))


def paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    return a if pa <= pb and pa <= pc else (b if pb <= pc else c)


def png(w, h, rows, depth=8, ctype=2, filters=(0,), extra=b''):
    """A PNG of raw scanlines `rows` (bytes each), row y filtered with filters[y % len]."""
    n = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ctype]
    bpp = max(1, n * depth // 8)
    raw, prev = b'', bytes(len(rows[0]))
    for y, line in enumerate(rows):
        f = filters[y % len(filters)]
        enc = bytearray()
        for i, v in enumerate(line):
            left = line[i - bpp] if i >= bpp else 0
            up_left = prev[i - bpp] if i >= bpp else 0
            pred = (0, left, prev[i], (left + prev[i]) >> 1, paeth(left, prev[i], up_left))[f]
            enc.append((v - pred) & 255)
        raw += bytes([f]) + bytes(enc)
        prev = line
    ihdr = struct.pack('>IIBBBBB', w, h, depth, ctype, 0, 0, 0)
    return (A.PNG_SIG + chunk(b'IHDR', ihdr) + extra + chunk(b'IDAT', zlib.compress(raw))
            + chunk(b'IEND', b''))


def solid(w, h, fn):
    """RGB rows from fn(x, y) -> (r, g, b)."""
    return [bytes(c for x in range(w) for c in fn(x, y)) for y in range(h)]


def write(path, w, h, fn):
    rows = solid(w, h, fn)
    with open(path, 'wb') as f:
        f.write(A.encode_png(w, h, b''.join(rows)))


class Png(unittest.TestCase):
    def test_every_filter_decodes_to_the_same_pixels(self):
        rows = solid(5, 5, lambda x, y: (x * 40, y * 50, (x * y * 13) % 256))
        want = A.decode_png(png(5, 5, rows))[2]
        for f in range(5):
            with self.subTest(filter=f):
                self.assertEqual(A.decode_png(png(5, 5, rows, filters=(f,)))[2], want)
        self.assertEqual(A.decode_png(png(5, 5, rows, filters=(0, 1, 2, 3, 4)))[2], want)
        self.assertEqual(tuple(want[(2 * 5 + 3) * 4:(2 * 5 + 3) * 4 + 4]), (120, 100, 78, 255))

    def test_the_writer_round_trips(self):
        w, h, rgba, alpha = A.decode_png(A.encode_png(4, 2, bytes(i % 256 for i in range(24))))
        self.assertEqual((w, h, alpha), (4, 2, False))
        self.assertEqual(bytes(rgba[0:4]), bytes((0, 1, 2, 255)))
        self.assertEqual(bytes(rgba[-4:]), bytes((21, 22, 23, 255)))

    def test_rgba_grey_alpha_and_sixteen_bit(self):
        rgba = A.decode_png(png(1, 1, [bytes((1, 2, 3, 4))], ctype=6))
        self.assertEqual((bytes(rgba[2]), rgba[3]), (bytes((1, 2, 3, 4)), True))
        ga = A.decode_png(png(1, 1, [bytes((9, 200))], ctype=4))
        self.assertEqual(bytes(ga[2]), bytes((9, 9, 9, 200)))
        deep = A.decode_png(png(1, 1, [bytes((0x12, 0x34, 0x56, 0x78, 0x9a, 0xbc))], depth=16))
        self.assertEqual(bytes(deep[2]), bytes((0x12, 0x56, 0x9a, 255)))

    def test_palette_with_transparency_and_low_bit_grey(self):
        plte = chunk(b'PLTE', bytes((255, 0, 0, 0, 0, 255))) + chunk(b'tRNS', bytes((0,)))
        w, h, rgba, alpha = A.decode_png(png(2, 1, [bytes((0b01000000,))], depth=2, ctype=3, extra=plte))
        # 0b01|00|...: index 1 (blue, opaque), then index 0 (red, alpha 0 from tRNS)
        self.assertEqual(bytes(rgba), bytes((0, 0, 255, 255, 255, 0, 0, 0)))
        self.assertTrue(alpha)
        grey = A.decode_png(png(4, 1, [bytes((0b00011011,))], depth=2, ctype=0))
        self.assertEqual([grey[2][i] for i in range(0, 16, 4)], [0, 85, 170, 255])

    def test_eight_bit_grey_and_rgb_colour_key_is_transparent(self):
        # tRNS on grey and RGB is one 16-bit sample per channel: pixels equal to it get alpha 0
        key = chunk(b'tRNS', bytes((0, 10, 0, 20, 0, 30)))
        w, h, rgba, alpha = A.decode_png(png(2, 1, [bytes((10, 20, 30, 10, 20, 31))], extra=key))
        self.assertEqual(bytes(rgba), bytes((10, 20, 30, 0, 10, 20, 31, 255)))
        self.assertTrue(alpha)
        key = chunk(b'tRNS', bytes((0, 7)))
        rgba = A.decode_png(png(2, 1, [bytes((7, 8))], ctype=0, extra=key))[2]
        self.assertEqual(bytes(rgba), bytes((7, 7, 7, 0, 8, 8, 8, 255)))

    def test_what_it_cannot_read_refuses(self):
        for data in (b'GIF89a....', png(1, 1, [b'\x00\x00\x00'])[:-30]):
            with self.assertRaises(A.ScoreError):
                A.decode_png(data)
        interlaced = bytearray(png(1, 1, [b'\x00\x00\x00']))
        interlaced[8 + 8 + 12] = 1          # IHDR's interlace byte
        with self.assertRaises(A.ScoreError):
            A.decode_png(bytes(interlaced))


class Colour(unittest.TestCase):
    # Sharma, Wu and Dalal's CIEDE2000 test data (pairs 1, 7, 13, 17 and 25)
    PAIRS = [((50, 2.6772, -79.7751), (50, 0, -82.7485), 2.0425),
             ((50, 0, 0), (50, -1, 2), 2.3669),
             ((50, 2.49, -0.001), (50, -2.49, 0.0009), 7.1792),
             ((50, 2.5, 0), (73, 25, -18), 27.1492),
             ((60.2574, -34.0099, 36.2677), (60.4626, -34.1751, 39.4387), 1.2644)]

    def test_ciede2000_matches_the_published_pairs(self):
        for a, b, want in self.PAIRS:
            with self.subTest(a=a, b=b):
                self.assertAlmostEqual(A.delta_e(a, b), want, places=4)
                self.assertAlmostEqual(A.delta_e(b, a), want, places=4)

    def test_lab_of_white_black_and_red(self):
        for got, want in ((A.lab((255, 255, 255)), (100, 0, 0)), (A.lab((0, 0, 0)), (0, 0, 0)),
                          (A.lab((255, 0, 0)), (53.24, 80.09, 67.20))):
            for g, w in zip(got, want):
                self.assertAlmostEqual(g, w, delta=0.05)

    def test_luminance(self):
        self.assertAlmostEqual(A.luminance(255, 255, 255), 1.0)
        self.assertEqual(A.luminance(0, 0, 0), 0.0)
        self.assertAlmostEqual(A.luminance(0, 255, 0), 0.7152)

    def test_palette_from_a_style_sheet_or_a_list(self):
        sheet = 'Sky #1E90FF (role: sky)\nGrass #228b22, again #1e90ff; not #12345 or #1234567'
        self.assertEqual(A.parse_palette(sheet), [(30, 144, 255), (34, 139, 34)])
        self.assertEqual(A.load_palette('ff0000, #00ff00'), [(255, 0, 0), (0, 255, 0)])
        with self.assertRaises(A.ScoreError):
            A.load_palette('red,green')

    def test_dominant_colours_biggest_first(self):
        px = [(250, 10, 10)] * 6 + [(10, 10, 250)] * 3 + [(10, 250, 10)]
        got = A.dominant_colours(px, 2)
        self.assertEqual([c for c, _ in got], [(250, 10, 10), (10, 10, 250)])
        self.assertEqual([s for _, s in got], [0.6, 0.3])

    def test_palette_distance_is_zero_on_the_palette_and_weighted(self):
        de, rows = A.palette_distance([((255, 0, 0), 0.5), ((0, 0, 255), 0.5)], [(255, 0, 0), (0, 0, 255)])
        self.assertAlmostEqual(de, 0.0)
        off = A.delta_e(A.lab((200, 0, 0)), A.lab((255, 0, 0)))
        de, rows = A.palette_distance([((255, 0, 0), 0.75), ((200, 0, 0), 0.25)], [(255, 0, 0)])
        self.assertAlmostEqual(de, off * 0.25 / 1.0)
        self.assertEqual(rows[1][3], (255, 0, 0))


def disc(cx, cy, r, fg, bg):
    return lambda x, y: fg if (x - cx) ** 2 + (y - cy) ** 2 <= r * r else bg


class Maps(unittest.TestCase):
    def img(self, w, h, fn):
        return A.Image(*A.decode_png(A.encode_png(w, h, b''.join(solid(w, h, fn)))))

    def test_iou_and_value_difference(self):
        self.assertEqual(A.iou([1, 1, 0, 0], [1, 0, 1, 0]), 1 / 3)
        self.assertEqual(A.iou([0, 0], [0, 0]), 1.0)
        self.assertAlmostEqual(A.value_difference([0.0, 1.0], [0.5, 0.5]), 0.5)

    def test_the_same_image_scores_perfectly(self):
        im = self.img(64, 64, disc(32, 32, 20, (200, 40, 40), (128, 128, 128)))
        got = A.score(im, im, [(200, 40, 40)])
        self.assertEqual((got['palette_de'], got['value_diff'], got['silhouette_iou']), (0.0, 0.0, 1.0))
        self.assertEqual(got['dominant'][0]['colour'], '#c82828')

    def test_a_shifted_silhouette_scores_its_overlap(self):
        a = self.img(64, 64, lambda x, y: (0, 0, 0) if x < 32 else (255, 255, 255))
        b = self.img(64, 64, lambda x, y: (0, 0, 0) if x < 16 or x >= 48 else (255, 255, 255))
        la, ma, _, _ = A.grid_maps(a)
        lb, mb, _, _ = A.grid_maps(b)
        self.assertAlmostEqual(A.value_difference(la, lb), 0.5)

    def test_the_mask_ignores_the_background_and_scales_to_the_grid(self):
        big = self.img(128, 128, disc(64, 64, 40, (10, 200, 10), (128, 128, 128)))
        small = self.img(64, 64, disc(32, 32, 20, (10, 200, 10), (128, 128, 128)))
        self.assertGreater(A.iou(A.grid_maps(big)[1], A.grid_maps(small)[1]), 0.95)
        off = self.img(64, 64, disc(16, 32, 12, (10, 200, 10), (128, 128, 128)))
        self.assertLess(A.iou(A.grid_maps(off)[1], A.grid_maps(small)[1]), 0.4)

    def test_alpha_makes_the_mask_when_the_image_has_transparency(self):
        rows = [bytes(c for x in range(4) for c in ((50, 50, 50, 255) if x < 2 else (50, 50, 50, 0)))
                for _ in range(4)]
        im = A.Image(*A.decode_png(png(4, 4, rows, ctype=6)))
        _, mask, _, _ = A.grid_maps(im, n=4)
        self.assertEqual(mask[:4], [True, True, False, False])

    def test_difference_image_is_doubled_luminance_at_the_render_size(self):
        a = self.img(8, 4, lambda x, y: (0, 0, 0))
        b = self.img(4, 2, lambda x, y: (255, 255, 255) if x == 0 else (0, 0, 0))
        w, h, rgb = A.difference_image(a, b)
        self.assertEqual((w, h), (4, 2))
        self.assertEqual(tuple(rgb[0:6]), (255, 255, 255, 0, 0, 0))


GREY = (128, 128, 128)


def square(x0, y0, x1, y1, fg, bg=GREY):
    return lambda x, y: fg if x0 <= x < x1 and y0 <= y < y1 else bg


class Numbers(unittest.TestCase):
    """The numbers added for the rubric, each with its `where`."""

    def img(self, w, h, fn):
        return A.Image(*A.decode_png(A.encode_png(w, h, b''.join(solid(w, h, fn)))))

    def test_a_shaded_entry_is_on_the_palette_by_hue_and_chroma(self):
        cutoff = A.load_rubric()['off_palette_cutoff']
        half = self.img(64, 64, lambda x, y: ((255, 0, 0) if x < 32 else (128, 0, 0))
                        if 16 <= y < 48 and 8 <= x < 56 else GREY)
        share, where = A.off_palette(*A.grid_maps(half)[2:], [(255, 0, 0)], cutoff)
        self.assertEqual((share, where), (0.0, 'none'))
        quarter = self.img(64, 64, lambda x, y: ((255, 0, 0) if x < 32 else (64, 0, 0))
                           if 16 <= y < 48 and 8 <= x < 56 else GREY)
        share, where = A.off_palette(*A.grid_maps(quarter)[2:], [(255, 0, 0)], cutoff)
        self.assertAlmostEqual(share, 0.5, delta=0.05)
        self.assertEqual(where, 'right (mean #400000, nearest #ff0000)')
        self.assertLess(A.hue_chroma_distance(A.lab((255, 0, 0)), A.lab((128, 0, 0))), cutoff)

    def test_off_palette_where_names_the_region_holding_most(self):
        im = self.img(60, 60, lambda x, y: (20, 200, 20) if x < 20 and y < 20 else
                      ((200, 30, 30) if 20 <= x < 40 and 20 <= y < 40 else GREY))
        share, where = A.off_palette(*A.grid_maps(im)[2:], [(200, 30, 30)], 12)
        self.assertAlmostEqual(share, 0.5, delta=0.02)
        self.assertTrue(where.startswith('top-left'), where)

    def test_off_palette_where_names_the_biggest_colour_not_a_blend_of_all(self):
        # Top-left: orange (nearest red) three times as much as cyan (nearest green); the blend of
        # the two, #bfaf37, is a colour on neither and its nearest entry is green.
        pal = [(200, 30, 30), (30, 30, 200), (30, 160, 30)]
        im = self.img(60, 60, lambda x, y: ((255, 160, 0) if x < 15 else (0, 220, 220))
                      if x < 20 and y < 20 else
                      ((200, 30, 30) if 20 <= x < 40 and 20 <= y < 40 else GREY))
        share, where = A.off_palette(*A.grid_maps(im)[2:], pal, 12)
        self.assertEqual(where, 'top-left (mean #ffa000, nearest #c81e1e)')

    def test_each_dominant_colour_carries_its_palette_verdict_and_test(self):
        # Near-black ink is 12.04 from the iron entry by full CIEDE2000 (palette_de's `de`) but
        # 5.17 by hue and chroma, the test off_palette_share uses: on the palette.
        im = self.img(64, 64, lambda x, y: ((2, 1, 1) if x < 32 else (255, 160, 0))
                      if 16 <= y < 48 and 8 <= x < 56 else GREY)
        got = A.score(None, im, [(0x2b, 0x2b, 0x33), (200, 30, 30)])
        rows = {d['colour']: d for d in got['dominant']}
        ink, orange = rows['#020101'], rows['#ffa000']
        self.assertGreater(ink['de'], 12)
        self.assertEqual((ink['verdict'], ink['hue_chroma']), ('in', 5.17))
        self.assertEqual(ink['test'], 'hue-chroma 5.17 to #2b2b33 <= cutoff 12')
        self.assertEqual(orange['verdict'], 'off')
        self.assertEqual(orange['test'], 'hue-chroma 27.74 to #c81e1e > cutoff 12')

    def test_a_centred_disc_frames_cleanly(self):
        im = self.img(64, 64, disc(32, 32, 16, (240, 240, 240), GREY))
        nums, where = A.frame_numbers(*A.grid_maps(im)[:2])
        self.assertLess(nums['centroid_offset'], 0.02)
        self.assertEqual(where['centroid_offset'], 'centre')
        self.assertAlmostEqual(nums['fg_share'], 3.14159 * 16 * 16 / 4096, delta=0.02)
        self.assertEqual((nums['edge_touch'], where['edge_touch']), (0.0, 'none'))
        self.assertEqual((nums['components'], where['components']), (1, 'none'))
        self.assertGreater(nums['fg_bg_dl'], 30)
        self.assertEqual(nums['value_range'], 0.0)

    def test_an_off_centre_subject_names_its_direction_even_inside_the_centre_region(self):
        for cx, cy, want in ((38, 32, 'right'), (26, 26, 'top-left'), (32, 44, 'bottom'),
                             (42, 42, 'bottom-right')):
            with self.subTest(at=(cx, cy)):
                im = self.img(64, 64, disc(cx, cy, 8, (240, 240, 240), GREY))
                nums, where = A.frame_numbers(*A.grid_maps(im)[:2])
                self.assertGreater(nums['centroid_offset'], 0.05)
                self.assertEqual(where['centroid_offset'], want)

    def test_a_cropped_subject_and_a_second_blob(self):
        im = self.img(64, 64, lambda x, y: (240, 240, 240) if (x - 60) ** 2 + (y - 32) ** 2 <= 144
                      or (x < 10 and y > 54) else GREY)
        nums, where = A.frame_numbers(*A.grid_maps(im)[:2])
        self.assertGreater(nums['edge_touch'], 0)
        self.assertEqual(where['edge_touch'], 'bottom, left, right')
        self.assertEqual((nums['components'], where['components']), (2, 'bottom-left'))
        self.assertGreater(nums['centroid_offset'], 0.2)

    def test_the_silhouette_where_follows_the_masks_not_the_luminance(self):
        concept = self.img(60, 60, square(20, 20, 40, 40, (255, 255, 255)))
        render = self.img(60, 60, lambda x, y: (10, 10, 10) if 20 <= x < 40 and 20 <= y < 40 else
                          ((255, 255, 255) if x < 10 and y < 10 else GREY))
        got = A.score(concept, render, [(255, 255, 255)])
        self.assertEqual(got['axes']['value']['where']['value_diff'], 'centre')
        self.assertEqual(got['axes']['shape']['where']['silhouette_iou'], 'top-left')


class Rubric(unittest.TestCase):
    SPEC = {'axis': 'palette', 'kind': 'score', 'better': 'lower', 'edges': [0.05, 0.12, 0.25, 0.4]}

    def test_band_edges_each_way(self):
        self.assertEqual([A.band(v, self.SPEC) for v in (0.0, 0.05, 0.1, 0.3, 0.4, 0.9)], [4, 4, 3, 1, 1, 0])
        up = dict(self.SPEC, better='higher', edges=[0.9, 0.8, 0.65, 0.5])
        self.assertEqual([A.band(v, up) for v in (1.0, 0.85, 0.7, 0.55, 0.1)], [4, 3, 2, 1, 0])
        within = dict(self.SPEC, better='within', edges=[[0.2, 0.6], [0.12, 0.7], [0.06, 0.8], [0.02, 0.9]])
        self.assertEqual([A.band(v, within) for v in (0.4, 0.65, 0.1, 0.85, 0.01)], [4, 3, 2, 1, 0])

    def test_score_numbers_set_the_band_and_ceiling_numbers_only_cap_under_their_framing(self):
        rubric = A.load_rubric()
        nums = {'off_palette_share': 0.1, 'edge_touch': 0.04, 'components': 1, 'fg_share': 0.4,
                'centroid_offset': 0.0, 'palette_de': 3.0, 'fg_bg_dl': 20.0, 'value_range': 5.0}
        where = {'off_palette_share': 'top', 'edge_touch': 'left'}
        bare = A.axes(nums, where, rubric)
        self.assertEqual((bare['palette']['band'], bare['palette']['where']), (3, {'off_palette_share': 'top'}))
        self.assertEqual([bare[a]['band'] for a in ('value', 'shape', 'materials', 'composition')], ['looked'] * 4)
        self.assertEqual([bare[a]['ceiling'] for a in A.AXES], [None] * 5)
        self.assertEqual(bare['shape']['numbers']['edge_touch'], 0.04)
        self.assertEqual(bare['value']['numbers'], {'fg_bg_dl': 20.0, 'value_range': 5.0})
        framed = A.axes(nums, where, rubric, 'centred')
        self.assertEqual((framed['shape']['band'], framed['shape']['ceiling']), ('looked', 2))
        self.assertEqual(framed['shape']['where'], {'edge_touch': 'left'})
        self.assertEqual((framed['composition']['band'], framed['composition']['ceiling']), ('looked', 4))
        paired = A.axes(dict(nums, silhouette_iou=0.95, value_diff=0.2), where, rubric, 'centred')
        self.assertEqual((paired['shape']['band'], paired['shape']['ceiling']), (4, 2))
        self.assertEqual(paired['value']['band'], 0)

    def test_a_missing_or_bad_rubric_refuses(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        with open(A.RUBRIC, encoding='utf-8') as f:
            good = json.load(f)
        no_table = json.loads(json.dumps(good))
        del no_table['bands']['fg_share']
        bad_edges = json.loads(json.dumps(good))
        bad_edges['bands']['value_diff']['edges'] = [0.1, 0.2]
        no_cutoff = dict(good, off_palette_cutoff=0)
        unordered = json.loads(json.dumps(good))
        unordered['bands']['value_diff']['edges'] = [0.1, 0.06, 0.03, 0.15]
        extra = json.loads(json.dumps(good))
        extra['bands']['detail_ratio'] = {'axis': 'shape', 'kind': 'ceiling', 'better': 'lower',
                                          'edges': [1, 2, 3, 4]}
        for name, body in (('missing', None), ('notjson', '{'), ('no_table', no_table),
                           ('bad_edges', bad_edges), ('no_cutoff', no_cutoff),
                           ('unordered', unordered), ('extra_without_framing', extra)):
            with self.subTest(name=name):
                path = os.path.join(tmp, name + '.json')
                if body is not None:
                    with open(path, 'w', encoding='utf-8') as f:
                        f.write(body if isinstance(body, str) else json.dumps(body))
                with self.assertRaises(A.ScoreError):
                    A.load_rubric(path)
        self.assertEqual(A.load_rubric(A.RUBRIC)['off_palette_cutoff'], good['off_palette_cutoff'])


class Cli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.repo = os.path.join(self.tmp, 'repo')
        os.makedirs(os.path.join(self.repo, '.git'))
        self.concept = os.path.join(self.repo, 'concept.png')
        self.render = os.path.join(self.repo, 'render.png')
        write(self.concept, 32, 32, disc(16, 16, 10, (200, 40, 40), (128, 128, 128)))
        write(self.render, 32, 32, disc(17, 16, 10, (190, 50, 40), (128, 128, 128)))

    def run_main(self, *args):
        with mock.patch('sys.stdout', new_callable=io.StringIO) as out, \
                mock.patch('sys.stderr', new_callable=io.StringIO) as err:
            code = A.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_writes_the_scores_the_difference_and_the_page(self):
        out = os.path.join(self.repo, 'art', 'round1')
        code, text, _ = self.run_main(self.concept, self.render, '--palette', '#c82828,#808080',
                                      '--out', out)
        self.assertEqual(code, 0)
        self.assertIn('SCORE palette_de=', text)
        with open(os.path.join(out, 'render_score.json'), encoding='utf-8') as f:
            got = json.load(f)
        self.assertGreater(got['silhouette_iou'], 0.8)
        self.assertLess(got['palette_de'], 5)
        self.assertEqual(got['palette'], ['#c82828', '#808080'])
        with open(os.path.join(out, 'render_diff.png'), 'rb') as f:
            self.assertEqual(A.decode_png(f.read())[:2], (32, 32))
        with open(os.path.join(out, 'render_compare.html'), encoding='utf-8') as f:
            page = f.read()
        self.assertEqual(page.count('<figure>'), 3)
        self.assertIn('silhouette IoU', page)

    def test_palette_from_the_style_sheet_file(self):
        sheet = os.path.join(self.repo, 'style.md')
        with open(sheet, 'w', encoding='utf-8') as f:
            f.write('| body | #c82828 |\n')
        code, _, _ = self.run_main(self.concept, self.render, '--palette', sheet, '--out',
                                   os.path.join(self.repo, 'o'), '--name', 'r1')
        self.assertEqual(code, 0)
        self.assertTrue(os.path.isfile(os.path.join(self.repo, 'o', 'r1_compare.html')))

    def test_out_outside_a_checkout_refuses_and_writes_nothing(self):
        out = os.path.join(self.tmp, 'scratch')
        code, _, err = self.run_main(self.concept, self.render, '--palette', '#ffffff', '--out', out)
        self.assertEqual(code, 2)
        self.assertIn('not inside a git checkout', err)
        self.assertFalse(os.path.exists(out))

    def test_a_name_that_leaves_out_refuses_and_writes_nothing(self):
        out = os.path.join(self.repo, 'art', 'o')
        for name in ('../../x', '..', 'a/b', 'a\\b', 'C:x'):
            with self.subTest(name=name):
                code, _, err = self.run_main(self.concept, self.render, '--palette', '#ffffff',
                                             '--out', out, '--name', name)
                self.assertEqual(code, 2)
                self.assertIn('plain file stem', err)
        self.assertFalse(os.path.exists(out))
        self.assertEqual(sorted(os.listdir(self.tmp)), ['repo'])

    def test_a_non_png_refuses(self):
        bad = os.path.join(self.repo, 'notes.png')
        with open(bad, 'w') as f:
            f.write('a prompt, not an image')
        code, _, err = self.run_main(self.concept, bad, '--palette', '#ffffff', '--out',
                                     os.path.join(self.repo, 'o'))
        self.assertEqual(code, 2)
        self.assertIn('not a PNG', err)

    def test_sheet_scores_each_image_alone_onto_one_page(self):
        out = os.path.join(self.repo, 'art', 'step0')
        code, text, _ = self.run_main('--sheet', self.concept, self.render, '--palette', '#c82828',
                                      '--out', out, '--name', 'step0', '--framing', 'centred')
        self.assertEqual(code, 0)
        self.assertEqual(text.count('SCORE '), 2)
        with open(os.path.join(out, 'step0_score.json'), encoding='utf-8') as f:
            got = json.load(f)
        self.assertEqual([r['label'] for r in got['images']], ['concept', 'render'])
        self.assertEqual(got['framing'], 'centred')
        first = got['images'][0]['axes']
        self.assertEqual((first['palette']['band'], first['shape']['band']), (4, 'looked'))
        self.assertIsNotNone(first['composition']['ceiling'])
        self.assertNotIn('silhouette_iou', got['images'][0])
        with open(os.path.join(out, 'step0_sheet.html'), encoding='utf-8') as f:
            page = f.read()
        self.assertEqual(page.count('<figure>'), 2)
        self.assertIn('composition looked (ceiling', page)

    def test_the_score_file_names_each_image_from_its_own_folder_with_its_hash(self):
        # The run folder is copied whole and then deleted: a name relative to the score file
        # stays good in the copy, and the hash proves which image it was.
        out = os.path.join(self.repo, 'art-run')
        os.makedirs(out)
        inside = os.path.join(out, 'piece.png')
        shutil.copy(self.concept, inside)
        code, _, _ = self.run_main('--sheet', inside, self.render, '--palette', '#c82828',
                                   '--out', out, '--name', 'step0')
        self.assertEqual(code, 0)
        with open(os.path.join(out, 'step0_score.json'), encoding='utf-8') as f:
            got = json.load(f)['images']
        self.assertEqual([r['image'] for r in got], ['piece.png', '../render.png'])
        with open(self.render, 'rb') as f:
            self.assertEqual(got[1]['image_sha256'], hashlib.sha256(f.read()).hexdigest())
        code, _, _ = self.run_main(inside, self.render, '--palette', '#c82828', '--out', out)
        self.assertEqual(code, 0)
        with open(os.path.join(out, 'render_score.json'), encoding='utf-8') as f:
            got = json.load(f)
        self.assertEqual((got['concept'], got['render']), ('piece.png', '../render.png'))
        self.assertEqual(len(got['concept_sha256']), 64)

    def test_what_the_new_forms_refuse(self):
        out = os.path.join(self.repo, 'o')
        for args, why in (
                (['--sheet', self.concept], '--sheet needs --name'),
                ([self.concept], 'give CONCEPT and RENDER'),
                ([self.concept, self.render, self.render], 'give CONCEPT and RENDER'),
                ([self.concept, self.render, '--framing', 'thirds'], "--framing 'thirds'")):
            with self.subTest(args=args):
                code, _, err = self.run_main(*args, '--palette', '#ffffff', '--out', out)
                self.assertEqual(code, 2)
                self.assertIn(why, err)
        with mock.patch.object(A, 'RUBRIC', os.path.join(self.tmp, 'none.json')):
            code, _, err = self.run_main(self.concept, self.render, '--palette', '#ffffff', '--out', out)
        self.assertEqual(code, 2)
        self.assertIn('cannot read the rubric', err)
        with open(A.RUBRIC, encoding='utf-8') as f:
            bad = json.load(f)
        bad['bands']['extra'] = {'axis': 'composition', 'better': 'lower', 'edges': [1, 2, 3, 4]}
        bad_path = os.path.join(self.tmp, 'bad.json')
        with open(bad_path, 'w', encoding='utf-8') as f:
            json.dump(bad, f)
        with mock.patch.object(A, 'RUBRIC', bad_path):
            code, _, err = self.run_main('--sheet', self.concept, '--palette', '#ffffff', '--out', out,
                                         '--name', 'x', '--framing', 'centred')
        self.assertEqual(code, 2)
        self.assertIn('band table for extra', err)
        self.assertFalse(os.path.exists(out))


if __name__ == '__main__':
    unittest.main()
