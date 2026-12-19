"""optional/comfy/render_glb.py: argument parsing and sheet layout, without Blender.

The module imports bpy only when Blender runs it; here the pure parts are imported and tested.

usage: python -m unittest tests.optional.comfy.test_render_glb -v
"""
import io
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CODE = os.path.join(HERE, '..', '..', '..', 'optional', 'comfy')
sys.path.insert(0, CODE)
import render_glb as R  # noqa: E402
from tests.platforms import windows_only


class Args(unittest.TestCase):
    def test_plain_form_is_unchanged(self):
        o = R.parse_args(['out.png', 'a.glb', 'b.glb'])
        self.assertEqual((o.out, o.files, o.grid, o.view, o.keep_tiles),
                         (os.path.abspath('out.png'), ['a.glb', 'b.glb'], None, '3/4', False))

    def test_grid_view_and_keep_tiles(self):
        o = R.parse_args(['--grid', '3', '--view', 'front', '--keep-tiles', 'out.png', 'a.glb'])
        self.assertEqual((o.grid, o.view, o.keep_tiles), (3, 'front', True))

    def test_unknown_view_refuses(self):
        with self.assertRaises(SystemExit):
            R.parse_args(['--grid', '2', '--view', 'top', 'out.png', 'a.glb'])

    def test_grid_must_be_positive(self):
        with self.assertRaises(SystemExit):
            R.parse_args(['--grid', '0', 'out.png', 'a.glb'])

    def test_needs_a_model(self):
        with self.assertRaises(SystemExit):
            R.parse_args(['out.png'])

    def test_argv_after_the_double_dash(self):
        self.assertEqual(R.script_args(['blender', '--python', 'x.py', '--', 'o.png', 'a.glb']),
                         ['o.png', 'a.glb'])
        self.assertEqual(R.script_args(['blender']), [])


class Plan(unittest.TestCase):
    def test_rows_of_views_by_default(self):
        tiles, cols, rows = R.plan(['a.glb', 'b.glb'], None, '3/4')
        self.assertEqual((cols, rows), (3, 2))
        self.assertEqual([(f, v) for f, v, _ in tiles],
                         [('a.glb', 'front'), ('a.glb', '3/4'), ('a.glb', 'side'),
                          ('b.glb', 'front'), ('b.glb', '3/4'), ('b.glb', 'side')])

    def test_grid_is_one_view_per_model_cols_wide(self):
        files = ['%d.glb' % i for i in range(5)]
        tiles, cols, rows = R.plan(files, 3, 'side')
        self.assertEqual((cols, rows), (3, 2))
        self.assertEqual([(f, v, d) for f, v, d in tiles], [(f, 'side', 90.0) for f in files])

    def test_grid_wider_than_the_models_shrinks(self):
        _, cols, rows = R.plan(['a.glb', 'b.glb'], 6, '3/4')
        self.assertEqual((cols, rows), (2, 1))

    def test_offsets_put_the_first_row_at_the_top(self):
        # Blender images are stored bottom row first
        self.assertEqual(R.dest_index(0, 0, cols=2, rows=2, tile=4), (1 * 4 + 0) * 8 + 0)
        self.assertEqual(R.dest_index(3, 0, cols=2, rows=2, tile=4), (0 * 4 + 0) * 8 + 4)
        self.assertEqual(R.dest_index(3, 2, cols=2, rows=2, tile=4), (0 * 4 + 2) * 8 + 4)


class Names(unittest.TestCase):
    def test_kept_tiles_are_named_for_the_compare_sheet(self):
        p = R.tile_path(os.path.join('d', 'sheet.png'), 0, os.path.join('m', 'sword.glb'), '3/4', True)
        self.assertEqual(p, os.path.join('d', 'sheet_sword_3q.png'))

    def test_a_model_named_twice_is_rendered_once(self):
        files = ['a.glb', os.path.join('.', 'a.glb'), 'b.glb', 'a.glb']
        self.assertEqual(R.unique_models(files), ['a.glb', 'b.glb'])

    def test_kept_tiles_of_two_models_with_one_name_differ(self):
        one, two = os.path.join('x', 'sword.glb'), os.path.join('y', 'sword.glb')
        stems = R.model_stems([one, two, 'shield.glb'])
        self.assertEqual(stems, {one: 'sword', two: 'sword_2', 'shield.glb': 'shield'})
        out = os.path.join('d', 'sheet.png')
        paths = {R.tile_path(out, i, m, '3/4', True, stems[m]) for i, m in enumerate([one, two])}
        self.assertEqual(paths, {os.path.join('d', 'sheet_sword_3q.png'),
                                 os.path.join('d', 'sheet_sword_2_3q.png')})

    def test_scratch_tiles_are_numbered(self):
        self.assertEqual(R.tile_path(os.path.join('d', 'sheet.png'), 4, 'a.glb', 'front', False),
                         os.path.join('d', '_tile_4.png'))

    def test_label(self):
        self.assertEqual(R.label('m/sword.glb', '3/4', 12345), 'sword.glb 3/4 12k tris')


def prints(path, code=0):
    """A stand-in for subprocess.run: the candidate python prints `path` as its sys.executable."""
    return mock.Mock(return_value=mock.Mock(returncode=code, stdout=(path or "") + "\n"))


class MachineLockRerun(unittest.TestCase):
    """A render re-runs Blender under the machine lock (kind render); only its own re-run skips."""

    ARGV = ['--grid', '2', 'out dir/sheet.png', 'a.glb']

    def fake_file(self, *parts):
        """A real empty file at tmp/parts..., so os.path.isfile is true for it."""
        path = os.path.join(self.tmp, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w").close()
        return path

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.python = self.fake_file("bin", "python.exe")

    def rerun(self, env, python=None, binary="blender.exe"):
        opts = R.parse_args(self.ARGV)
        tool = self.fake_file("tool", "machine_lock.py")
        clean = {k: v for k, v in os.environ.items() if k not in ("MACHINE_LOCK_RUN", R.RERUN_ENV)}
        with mock.patch.dict(os.environ, dict(clean, **env), clear=True), \
                mock.patch.object(R, "MACHINE_LOCK_TOOL", tool), \
                mock.patch.object(R.shutil, "which", return_value=python or self.python), \
                mock.patch.object(R.subprocess, "run", prints(python or self.python)), \
                mock.patch.object(R.subprocess, "call", return_value=0) as call, \
                mock.patch.object(R.sys, "exit") as exit_:
            R.machine_lock_rerun(opts, self.ARGV, binary)
            left = os.environ.get(R.RERUN_ENV)
        return call, exit_, left

    def refused(self, python, binary="blender.exe"):
        opts = R.parse_args(self.ARGV)
        tool = self.fake_file("tool", "machine_lock.py")
        with mock.patch.object(R, "MACHINE_LOCK_TOOL", tool), \
                mock.patch.object(R.shutil, "which", return_value=python), \
                mock.patch.object(R.subprocess, "run", prints(python)), \
                mock.patch.object(R.subprocess, "call") as call, \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            with self.assertRaises(SystemExit) as e:
                R.machine_lock_rerun(opts, self.ARGV, binary)
        self.assertEqual(e.exception.code, 2)
        call.assert_not_called()
        self.assertIn("refused: no usable python", err.getvalue())

    def test_a_missing_python_refuses(self):
        self.refused(os.path.join(self.tmp, "nope", "python.exe"))

    @windows_only("App Execution Aliases are Windows'")
    def test_a_windowsapps_stub_refuses(self):
        self.refused(self.fake_file("Microsoft", "WindowsApps", "python.exe"))

    def test_blender_as_the_python_refuses(self):
        self.refused(self.python, binary=self.python)

    def test_an_alias_runs_the_python_it_resolves_to(self):
        alias = self.fake_file("Microsoft", "WindowsApps", "python.exe")
        with mock.patch.object(R.subprocess, "run", prints(self.python)) as run:
            self.assertEqual(R.usable_python(alias, "blender.exe"), self.python)
        self.assertEqual(run.call_args[0][0], [alias, "-c", "import sys;print(sys.executable)"])
        self.assertIn("timeout", run.call_args[1])

    def test_a_stub_that_fails_is_rejected(self):
        stub = self.fake_file("Microsoft", "WindowsApps", "python.exe")
        for run in (prints("", code=9009), prints(""), mock.Mock(side_effect=OSError("stub")),
                    mock.Mock(side_effect=R.subprocess.TimeoutExpired("python", 10))):
            with mock.patch.object(R.subprocess, "run", run):
                self.assertIsNone(R.usable_python(stub, "blender.exe"))

    def test_an_alias_that_resolves_to_blender_is_rejected(self):
        blender = self.fake_file("Blender", "blender.exe")
        with mock.patch.object(R.subprocess, "run", prints(blender)):
            self.assertIsNone(R.usable_python(self.python, blender))

    def test_a_real_python_is_used_to_run_the_tool(self):
        call, _, _ = self.rerun({})
        self.assertEqual(call.call_args[0][0][0], self.python)

    def test_a_script_error_in_blender_exits_nonzero(self):
        call, _, _ = self.rerun({})
        cmd = call.call_args[0][0]
        self.assertEqual(cmd[cmd.index("--python-exit-code") + 1], "1")
        self.assertGreater(cmd.index("--python-exit-code"), cmd.index("--"))
        self.assertLess(cmd.index("--python-exit-code"), cmd.index("--python"))

    def test_no_enclosing_run_takes_a_render_slot(self):
        call, exit_, _ = self.rerun({})
        self.assertEqual(call.call_count, 1)
        cmd = call.call_args[0][0]
        self.assertEqual(cmd[cmd.index("--kind") + 1], "render")
        self.assertEqual(cmd[cmd.index("--slug") + 1], "render-sheet")
        self.assertEqual(call.call_args[1]["env"][R.RERUN_ENV], "1")
        exit_.assert_called_once_with(0)

    def test_the_rerun_is_blender_on_this_script_with_the_same_arguments(self):
        call, _, _ = self.rerun({})
        cmd = call.call_args[0][0]
        run = cmd[cmd.index("--") + 1:]
        self.assertEqual(run[:6], ["blender.exe", "--background", "--python-exit-code", "1",
                                   "--python", os.path.abspath(R.__file__)])
        self.assertEqual(run[6:], ["--"] + self.ARGV)

    def test_an_enclosing_run_still_goes_through_the_tool(self):
        call, exit_, _ = self.rerun({"MACHINE_LOCK_RUN": "r-cpu-run"})
        self.assertEqual(call.call_count, 1)
        exit_.assert_called_once_with(0)

    def test_its_own_rerun_skips_and_consumes_the_marker(self):
        call, exit_, left = self.rerun({"MACHINE_LOCK_RUN": "r-render", R.RERUN_ENV: "1"})
        call.assert_not_called()
        exit_.assert_not_called()
        self.assertIsNone(left)

    def test_no_tool_refuses_rather_than_render_unlocked(self):
        opts = R.parse_args(self.ARGV)
        clean = {k: v for k, v in os.environ.items() if k not in ("MACHINE_LOCK_RUN", R.RERUN_ENV)}
        with mock.patch.dict(os.environ, clean, clear=True), \
                mock.patch.object(R, "MACHINE_LOCK_TOOL", os.path.join(HERE, "no-such-tool.py")), \
                mock.patch.object(R.subprocess, "call") as call, \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            with self.assertRaises(SystemExit) as e:
                R.machine_lock_rerun(opts, self.ARGV, "blender.exe")
        self.assertEqual(e.exception.code, 2)
        call.assert_not_called()
        self.assertIn("refused", err.getvalue())

    def test_main_asks_for_the_slot_before_rendering(self):
        fake_bpy = mock.MagicMock()
        fake_bpy.app.binary_path = "blender.exe"
        with mock.patch.object(R, "bpy", fake_bpy), \
                mock.patch.object(R, "machine_lock_rerun", side_effect=SystemExit(0)) as rerun:
            with self.assertRaises(SystemExit):
                R.main(self.ARGV)
        rerun.assert_called_once()
        self.assertEqual(rerun.call_args[0][1:], (self.ARGV, "blender.exe"))
        fake_bpy.ops.wm.read_factory_settings.assert_not_called()


class Modes(unittest.TestCase):
    def test_turnaround_and_filmstrip_args(self):
        o = R.parse_args(['--turnaround', 'out.png', 'a.glb'])
        self.assertTrue(o.turnaround)
        o = R.parse_args(['--filmstrip', '--frames', '6', '--clips', 'walk,run', 'out.png', 'a.glb'])
        self.assertEqual((o.filmstrip, o.frames, o.clips, o.view), (True, 6, 'walk,run', 'side'))
        self.assertEqual(R.parse_args(['--filmstrip', '--view', 'front', 'o.png', 'a.glb']).view, 'front')

    def test_the_modes_exclude_each_other(self):
        for args in (['--grid', '2', '--turnaround'], ['--turnaround', '--filmstrip'],
                     ['--grid', '2', '--filmstrip']):
            with self.subTest(args=args), mock.patch('sys.stderr', new_callable=io.StringIO):
                with self.assertRaises(SystemExit):
                    R.parse_args(args + ['out.png', 'a.glb'])

    def test_turnaround_is_eight_views_45_degrees_apart_one_row_per_model(self):
        tiles, cols, rows = R.plan(['a.glb', 'b.glb'], None, '3/4', turnaround=True)
        self.assertEqual((cols, rows, len(tiles)), (8, 2, 16))
        self.assertEqual([d for _, _, d in tiles[:8]], [0, 45, 90, 135, 180, 225, 270, 315])
        self.assertEqual(tiles[9][:2], ('b.glb', 'az045'))
        self.assertEqual(os.path.basename(R.tile_path('o/sheet.png', 1, 'a.glb', 'az045', True)),
                         'sheet_a_az045.png')

    def test_frame_samples(self):
        self.assertEqual(R.frame_samples(1, 25, 4), [1, 9, 17, 25])
        self.assertEqual(R.frame_samples(1, 3, 8), [1, 2, 3])
        self.assertEqual(R.frame_samples(0.0, 10.0, 1), [0])
        self.assertEqual(R.frame_samples(5, 5, 4), [5])

    def test_onion_skin_draws_the_last_frame_whole_and_earlier_ones_fainter(self):
        bg = (0.0, 0.0, 0.0)
        first = [1.0, 0, 0, 1,  0, 0, 0, 1,  0, 0, 0, 1]
        last = [0, 0, 0, 1,  0, 0, 0, 1,  0, 1.0, 0, 1]
        got = R.onion_skin([first, last], bg)
        self.assertAlmostEqual(got[0], 0.25)            # the first frame at weight 0.25
        self.assertEqual(got[4:7], [0, 0, 0])           # background where no frame differs
        self.assertEqual(got[8:11], [0, 1.0, 0])        # the last frame whole
        self.assertEqual(got[3::4], [1, 1, 1])          # alpha kept
        self.assertEqual(R.onion_skin([first], bg)[:3], [1.0, 0, 0])
        self.assertEqual(R.onion_skin([], bg), [])

    def test_onion_skin_on_a_transparent_background_makes_every_frame_opaque(self):
        # tiles rendered with a transparent film: background (0, 0, 0, 0)
        first = [0.6, 0.6, 0.6, 1.0,  0, 0, 0, 0]
        last = [0, 0, 0, 0,  0.6, 0.6, 0.6, 1.0]
        got = R.onion_skin([first, last], (0.0, 0.0, 0.0, 0.0))
        self.assertAlmostEqual(got[0], 0.15)            # the first frame, faint
        self.assertEqual(got[3], 1.0)
        self.assertEqual(got[4:8], [0.6, 0.6, 0.6, 1.0])  # the last frame whole, opaque
        self.assertEqual(R.onion_skin([[0, 0, 0, 0]], (0.0, 0.0, 0.0, 0.0)), [0.0, 0.0, 0.0, 0.0])

    def test_strip_tile_names(self):
        p = R.strip_tile_path(os.path.join('o', 'strip.png'), 3, 'hero', 'Walk Cycle', 12, True)
        self.assertEqual(os.path.basename(p), 'strip_hero_Walk-Cycle_f0012.png')
        p = R.strip_tile_path(os.path.join('o', 'strip.png'), 3, 'hero', 'walk', None, True)
        self.assertEqual(os.path.basename(p), 'strip_hero_walk_onion.png')
        self.assertEqual(R.strip_tile_path(os.path.join('o', 's.png'), 3, 'h', 'w', 1, False),
                         os.path.join('o', '_tile_3.png'))
        self.assertEqual(R.safe_name('../..'), 'clip')

    def test_the_new_modes_write_only_inside_a_checkout(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        loose = os.path.join(tmp, 'sheet.png')
        self.assertIsNone(R.out_refusal(R.parse_args([loose, 'a.glb'])))
        for mode in ('--turnaround', '--filmstrip'):
            self.assertIn('not inside a git checkout', R.out_refusal(R.parse_args([mode, loose, 'a.glb'])))
        os.makedirs(os.path.join(tmp, '.git'))
        self.assertIsNone(R.out_refusal(R.parse_args(['--turnaround', loose, 'a.glb'])))

    def test_a_relative_out_is_absolute_and_a_foreign_cwd_is_refused(self):
        # Blender resolved a relative scene.render.filepath against the drive root, not the cwd the
        # check used; so OUT, and every tile path made from it, must be absolute before either.
        tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        inside, outside = os.path.join(tmp, 'repo'), os.path.join(tmp, 'elsewhere')
        os.makedirs(os.path.join(inside, '.git'))
        os.makedirs(outside)
        old = os.getcwd()
        self.addCleanup(os.chdir, old)
        for mode in ('--turnaround', '--filmstrip'):
            os.chdir(inside)
            o = R.parse_args([mode, os.path.join('art', 'sheet.png'), 'a.glb'])
            self.assertEqual(o.out, os.path.join(inside, 'art', 'sheet.png'))
            self.assertTrue(os.path.isabs(R.strip_tile_path(o.out, 0, 'm', 'walk', 1, False)))
            self.assertIsNone(R.out_refusal(o))
            os.chdir(outside)
            with mock.patch.object(R.B, 'find_blender', return_value='C:/B/blender.exe'),                     mock.patch.object(R, 'machine_lock_rerun') as rerun,                     mock.patch('sys.stderr', new_callable=io.StringIO) as err:
                with self.assertRaises(SystemExit) as e:
                    R.launch([mode, os.path.join('art', 'sheet.png'), 'a.glb'])
            self.assertEqual(e.exception.code, 2)
            self.assertIn('not inside a git checkout', err.getvalue())
            rerun.assert_not_called()
        self.assertEqual(os.listdir(outside), [])

    def test_plain_python_finds_blender_and_relaunches_under_the_lock(self):
        with mock.patch.object(R.B, 'find_blender', return_value='C:/B/blender.exe'), \
                mock.patch.object(R, 'machine_lock_rerun', side_effect=SystemExit(0)) as rerun:
            with self.assertRaises(SystemExit):
                R.launch(['out.png', 'a.glb'])
        self.assertEqual(rerun.call_args[0][1:], (['out.png', 'a.glb'], 'C:/B/blender.exe'))

    def test_plain_python_without_blender_refuses(self):
        with mock.patch.object(R.B, 'find_blender', side_effect=R.B.Refused('no Blender found')), \
                mock.patch.object(R, 'machine_lock_rerun') as rerun, \
                mock.patch('sys.stderr', new_callable=io.StringIO) as err:
            with self.assertRaises(SystemExit) as e:
                R.launch(['out.png', 'a.glb'])
        self.assertEqual(e.exception.code, 2)
        self.assertIn('no Blender found', err.getvalue())
        rerun.assert_not_called()


if __name__ == '__main__':
    unittest.main()
