"""kitlib.modulemap.deps and tools/module_deps.py (docs/module-map.md "Module deps"): every Gradle
module and C# project edge is one the lists allow, on planted trees."""
import contextlib
import io
import json
import os
import re
import sys
import unittest
from unittest import mock

from kitlib import pieces
from kitlib.modulemap import check as C
from kitlib.modulemap import deps as D
from tests.gitfixture import TempRepo, fixture_env
from tests.modulemap._fixtures import Tree, csproj as proj

KIT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(KIT_ROOT, 'tools'))
import module_deps as cli  # noqa: E402

CONVENTIONS = 'buildSrc/src/main/kotlin/x.class-init-probe.gradle.kts'
CONVENTIONS_ID = 'x.java-conventions'
PROBE_ID = 'x.class-init-probe'
BASE_ID = 'x.java-base-conventions'
PROBE = {'script': CONVENTIONS, 'plugins': [CONVENTIONS_ID, PROBE_ID]}
ROOT_BUILD = D.ROOT_BUILD

TABLE = pieces.load({'schema': 1, 'pieces': [
    {'id': 'api', 'group': 'shared', 'kind': 'gradle', 'gradle': ':api', 'dir': 'shared/api'},
    {'id': 'ids', 'group': 'shared', 'kind': 'gradle', 'gradle': ':ids', 'dir': 'shared/ids'},
    {'id': 'app', 'group': 'worker', 'kind': 'gradle', 'gradle': ':app', 'dir': 'worker/app'},
    {'id': 'Wire', 'group': 'shared', 'kind': 'dotnet', 'dir': 'shared/Wire'},
    {'id': 'Host', 'group': 'node', 'kind': 'dotnet', 'dir': 'node/Host'},
    {'id': 'Host.Tests', 'group': 'node', 'kind': 'dotnet', 'dir': 'node/Host.Tests'},
    {'id': 'Ui.Tests', 'group': 'brain', 'kind': 'dotnet', 'dir': 'brain/Ui.Tests'},
    {'id': 'notes', 'group': 'brain', 'kind': 'docs', 'dir': 'brain/notes.md'},
]})

FILES = {
    CONVENTIONS: 'dependencies {\n    classInitProbe(testFixtures(project(":api")))\n}\n',
    'shared/api/build.gradle.kts': 'plugins { id("%s") }\napply(from = rootDir.resolve("shared/ids/use.gradle.kts"))\n'
                                   % CONVENTIONS_ID,
    'shared/ids/use.gradle.kts': 'dependencies { compileOnly(project(":ids")) }\n',
    'shared/ids/build.gradle.kts': 'plugins { id("%s") }\n// project(":app") in a comment\n' % CONVENTIONS_ID,
    'worker/app/build.gradle.kts': 'plugins { java }\nimplementation(project(":api"))\n',
    'shared/Wire/Wire.csproj': '<Project></Project>\n',
    'node/Host/Host.csproj': '<ProjectReference Condition="x" Include="..\\..\\shared\\Wire\\Wire.csproj" />\n',
    'node/Host.Tests/Host.Tests.csproj': '<ProjectReference Include="..\\Host\\Host.csproj" />\n'
                                         '<Compile Include="TestSupport\\Own.cs" />\n',
    'brain/Ui.Tests/Ui.Tests.csproj': '<ProjectReference Include="..\\..\\shared\\Wire\\Wire.csproj" />\n'
                                      '<Compile Include="..\\..\\node\\Host.Tests\\TestSupport\\A.cs;'
                                      '..\\..\\node\\Host.Tests\\TestSupport\\B.cs" Link="x" />\n',
}

LISTED = '\n'.join([
    'module app',
    'piece api', 'piece ids', 'piece app', 'piece Wire', 'piece Host', 'piece Host.Tests', 'piece Ui.Tests',
    'deps api | ids',
    'deps ids | api | test-only: the class-init probe',
    'deps app | api',
    'deps Host | Wire',
    'deps Host.Tests | Host',
    'deps Ui.Tests | Wire',
    'deps Ui.Tests | Host.Tests | transitional: compiles its TestSupport; EX-RECORD',
    'deps-stage refuse',
    ''])

IDS = D.code_pieces(TABLE)


def edges(files=None, probe=PROBE):
    files = files or FILES
    return D.build_edges(TABLE, files.get, set(files), probe)


def planted(lists_text=LISTED, files=None):
    return D.check(IDS, D.Lists(lists_text), edges(files))


class Edges(unittest.TestCase):

    def test_the_build_project_and_probe_and_link_edges(self):
        self.assertEqual(edges(), {
            'api': {'ids': 'build'},
            'ids': {'api': 'probe'},
            'app': {'api': 'build'},
            'Wire': {},
            'Host': {'Wire': 'build'},
            'Host.Tests': {'Host': 'build'},
            'Ui.Tests': {'Wire': 'build', 'Host.Tests': 'link'},
        })

    def test_no_probe_configured_gives_no_probe_edge(self):
        self.assertEqual(edges(probe=None)['ids'], {})

    def test_a_module_without_the_conventions_plugin_has_no_probe_edge(self):
        probe = (FILES[CONVENTIONS], PROBE['plugins'])
        self.assertEqual(D.gradle_edges('implementation(project(":x"))\n', 'y', probe=probe), {'x': 'build'})
        self.assertEqual(D.gradle_edges('id("%s")\n' % CONVENTIONS_ID, 'api', probe=probe), {})
        # The probe's own plugin brings its edge; a plugin the config does not name brings none.
        self.assertEqual(D.gradle_edges('id("%s")\n' % PROBE_ID, 'y', probe=probe), {'api': 'probe'})
        self.assertEqual(D.gradle_edges('id("%s")\n' % BASE_ID, 'y', probe=probe), {})

    def test_an_applied_script_s_edges_are_the_module_s_and_an_unknown_apply_form_fails(self):
        self.assertEqual(D.applied_scripts('apply(from = rootDir.resolve("a/b.gradle.kts"))\n'
                                           'apply(from = layout.projectDirectory.file("w.gradle.kts"))\n'
                                           '// apply(from = nonsense)\n', 'shared/m'),
                         ['a/b.gradle.kts', 'shared/m/w.gradle.kts'])
        with self.assertRaises(D.DepsError):
            D.applied_scripts('apply(from = somewhere())\n', 'shared/m')
        self.assertEqual(D.gradle_edges('', 'api', ['compileOnly(project(":ids"))']), {'ids': 'build'})

    def test_an_apply_block_is_read_and_a_from_outside_one_is_not(self):
        self.assertEqual(D.applied_scripts('apply { from(rootDir.resolve("a/b.gradle.kts")) }\n'
                                           'apply {\n    plugin("java")\n    from(file("w.gradle.kts"))\n}\n'
                                           'tasks.jar { from(x) }\nthing.apply { from(y) }\n', 'shared/m'),
                         ['a/b.gradle.kts', 'shared/m/w.gradle.kts'])
        with self.assertRaises(D.DepsError):
            D.applied_scripts('apply { from(somewhere()) }\n', 'shared/m')

    def test_a_string_is_no_code_and_a_comment_is_none_either(self):
        self.assertEqual(D.applied_scripts('throw E("    apply(from = rootDir.resolve(\\"a.gradle.kts\\"))")\n'
                                           '/* apply(from = nonsense) */\n', 'm'), [])
        self.assertEqual(D.project_names('val u = "https://x" ; api(project(":ids"))\n'
                                         'val s = "project(:ids)"\nval t = """\nproject(":app")\n"""\n'
                                         '/* project(":api") */ val c = \'"\'\nval p = "projects.app"\n'), ['ids'])

    def test_the_project_forms_are_read_and_any_other_fails(self):
        self.assertEqual(D.project_names('project(":a")\nproject(path = ":b")\n'
                                         'project(path = ":c", configuration = "d")\n'
                                         'project(configuration = "e", path = ":f")\nproject(":g", "h")\n'),
                         ['a', 'b', 'c', 'f', 'g'])
        self.assertEqual(D.project_names('api(projects.ids)\napi(projects.retributionApi)\nsubprojects.size\n'),
                         ['ids', 'retribution-api'])
        for form in ('project(mapOf("path" to ":x"))', 'project(":$name")', 'project(":" + x)', 'project(":a:b")',
                     'project(name)'):
            with self.subTest(form=form), self.assertRaises(D.DepsError):
                D.project_names(form)

    def test_a_props_file_s_relative_include_is_the_project_s_and_its_this_file_include_its_own(self):
        text = ('<!-- <ProjectReference Include="commented.csproj" /> -->\n'
                '<ProjectReference Include="sub\\A.csproj" />\n'
                '<ProjectReference Include="$(MSBuildThisFileDirectory)shared\\B.csproj" />\n')
        self.assertEqual(D.csproj_edges(text, 'node/Host', '')[0], ['node/Host/sub/A.csproj', 'shared/B.csproj'])
        self.assertEqual(D.csproj_edges(text, 'node/Host', 'node')[0],
                         ['node/Host/sub/A.csproj', 'node/shared/B.csproj'])
        self.assertEqual(D.csproj_edges(text, 'node/Host')[0], ['node/Host/sub/A.csproj', 'node/Host/shared/B.csproj'])
        self.assertEqual(D.props_paths('node/Host'), ['node/Host/Directory.Build.props', 'node/Directory.Build.props',
                                                      'Directory.Build.props'])

    def test_a_reference_s_include_may_follow_other_attributes_and_be_single_quoted(self):
        self.assertEqual(D.csproj_edges('<ProjectReference Condition="a" Include="..\\W\\W.csproj" />', 'x/H')[0],
                         ['x/W/W.csproj'])
        self.assertEqual(D.csproj_edges("<ProjectReference Include = '..\\W\\W.csproj' />\n"
                                        "<Compile Include='..\\C\\A.cs;..\\C\\B.cs' />", 'x/H'),
                         (['x/W/W.csproj'], ['x/C/A.cs', 'x/C/B.cs']))

    def test_the_csproj_set_must_be_the_c_sharp_pieces(self):
        real = sorted(p for p in FILES if p.endswith('.csproj'))
        self.assertEqual(D.csproj_errors(TABLE, real), [])
        errors = D.csproj_errors(TABLE, [p for p in real if p != 'node/Host/Host.csproj'] + ['node/Stray/Stray.csproj'])
        self.assertEqual(errors, ["node/Stray/Stray.csproj: a csproj that is no C# piece's <dir>/<id>.csproj (add its "
                                  'piece to the pieces table (.kit.json "pieces"), and its piece and deps lines)',
                                  'Host: a C# piece with no tracked Host.csproj'])

    def test_an_msbuild_property_item_or_metadata_form_in_an_include_is_not_checked(self):
        for form in ('$(SolutionDir)src/B/B.csproj', '@(Refs)', '%(Identity).csproj', 'x/$(Configuration)/B.csproj'):
            with self.subTest(form), self.assertRaisesRegex(D.DepsError, re.escape(form)):
                D.csproj_edges('<ProjectReference Include="%s" />' % form, 'x/H')
        with self.assertRaisesRegex(D.DepsError, re.escape('$(SolutionDir)')):
            D.csproj_edges('<Compile Include="A.cs;$(SolutionDir)B.cs" />', 'x/H')

    def test_a_compile_item_in_its_own_folder_is_no_edge(self):
        refs, compiles = D.csproj_edges(FILES['node/Host.Tests/Host.Tests.csproj'], 'node/Host.Tests')
        self.assertEqual(refs, ['node/Host/Host.csproj'])
        self.assertEqual(compiles, ['node/Host.Tests/TestSupport/Own.cs'])


APP_BUILD = FILES['worker/app/build.gradle.kts']
APPLY_ONE = 'apply(from = rootDir.resolve("one.gradle.kts"))\n'
EDGE = 'dependencies { implementation(project(":ids")) }\n'
APP_EDGE = 'app -> ids: a build edge'
WIRE_EDGE = 'Host.Tests -> Wire: a build edge'
LINK_EDGE = 'Host -> Host.Tests: a link edge'
# Each form plants one edge the lists do not name: {form: (the files planted, the edge's error)}.
UNLISTED = {
    'apply block': ({'worker/app/build.gradle.kts': APP_BUILD + 'apply { from(rootDir.resolve("one.gradle.kts")) }\n',
                     'one.gradle.kts': EDGE}, APP_EDGE),
    'nested applied script': ({'worker/app/build.gradle.kts': APP_BUILD + APPLY_ONE,
                               'one.gradle.kts': 'apply(from = rootDir.resolve("two.gradle.kts"))\n',
                               'two.gradle.kts': EDGE}, APP_EDGE),
    'project path': ({'worker/app/build.gradle.kts': APP_BUILD + 'api(project(path = ":ids", configuration = "c"))\n'},
                     APP_EDGE),
    'projects accessor': ({'worker/app/build.gradle.kts': APP_BUILD + 'api(projects.ids)\n'}, APP_EDGE),
    'subprojects': ({ROOT_BUILD: 'subprojects {\n    %s}\n' % EDGE}, APP_EDGE),
    'allprojects': ({ROOT_BUILD: 'allprojects {\n    %s}\n' % EDGE}, APP_EDGE),
    'a script subprojects applies': ({ROOT_BUILD: 'subprojects {\n    %s}\n' % APPLY_ONE, 'one.gradle.kts': EDGE},
                                     APP_EDGE),
    'subprojects in a script the root applies': ({ROOT_BUILD: APPLY_ONE,
                                                  'one.gradle.kts': 'subprojects {\n    %s}\n' % EDGE}, APP_EDGE),
    'single-quoted reference': ({'node/Host.Tests/Host.Tests.csproj':
                                 FILES['node/Host.Tests/Host.Tests.csproj']
                                 + "<ProjectReference Include='..\\..\\shared\\Wire\\Wire.csproj' />\n"}, WIRE_EDGE),
    'single-quoted compile': ({'node/Host/Host.csproj': FILES['node/Host/Host.csproj']
                               + "<Compile Include='..\\Host.Tests\\TestSupport\\A.cs' />\n"}, LINK_EDGE),
    'props reference': ({'node/Directory.Build.props':
                         '<ProjectReference Include="$(MSBuildThisFileDirectory)..\\shared\\Wire\\Wire.csproj" />\n'},
                        WIRE_EDGE),
    'props compile': ({'node/Host/Directory.Build.props':
                       '<Compile Include="$(MSBuildThisFileDirectory)..\\Host.Tests\\TestSupport\\A.cs" />\n'},
                      LINK_EDGE),
}


class Kinds(unittest.TestCase):

    def test_a_kind_note_must_match_the_configuration(self):
        lists = D.Lists(LISTED.replace('deps app | api', 'deps app | api | compileOnly: x')
                        .replace('deps api | ids', 'deps api | ids | test-only: x'))
        confs = D.build_configs(TABLE, FILES.get, set(FILES), PROBE)
        self.assertEqual(confs['app'], {'api': {'implementation'}})
        self.assertEqual(confs['api'], {'ids': {'compileOnly'}})
        self.assertEqual(confs['ids'], {'api': {'classInitProbe'}})
        tests = ['classInitProbe']
        self.assertEqual([e.split(':')[0] for e in D.kind_errors(lists, confs, tests)], ['api -> ids', 'app -> api'])
        self.assertEqual(D.kind_errors(D.Lists(LISTED), confs, tests), [])
        ok = {'app': {'api': {'compileOnly', 'testImplementation'}}, 'api': {'ids': {'testCompileOnly'}}}
        self.assertEqual(D.kind_errors(lists, ok, tests), [])

    def test_a_test_configuration_beyond_test_star_is_the_config_s(self):
        lists = D.Lists(LISTED)
        confs = D.build_configs(TABLE, FILES.get, set(FILES), PROBE)
        self.assertEqual([e.split(':')[0] for e in D.kind_errors(lists, confs)], ['ids -> api'])

    def test_the_configuration_is_the_enclosing_call(self):
        text = ('compileOnly(project(":a"))\ntestImplementation(testFixtures(project(":b")))\n'
                'api(projects.c)\nadd(g.name, project(":d"))\n')
        self.assertEqual(sorted(D.project_uses(text)),
                         [('a', 'compileOnly'), ('b', 'testImplementation'), ('c', 'api'), ('d', '?')])


class ListsGrammar(unittest.TestCase):

    def test_an_empty_or_absent_note_is_valid(self):
        self.assertEqual(D.Lists('deps a | b |\ndeps a | c\n').deps, {'a': {'b': '', 'c': ''}})
        self.assertEqual(D.Lists('deps a | b |\n').errors, [])

    def test_a_malformed_line_is_an_error_naming_its_line_and_another_keyword_is_ignored(self):
        text = '# a comment\nmodule worker\nallowed w | x | y\ndeps x\npiece a | b\ndeps-stage maybe\ndeps | y\n' \
               'deps a |  | n\npiece\n'
        lists = D.Lists(text, 'lists.txt')
        self.assertEqual([e.split(':', 2)[:2] for e in lists.errors],
                         [['lists.txt', '4'], ['lists.txt', '5'], ['lists.txt', '6'], ['lists.txt', '7'],
                          ['lists.txt', '8'], ['lists.txt', '9']])
        self.assertEqual((lists.pieces, lists.deps, lists.stage), ([], {}, None))

    def test_the_lists_errors_are_check_s_errors(self):
        errors, _ = planted(LISTED + 'deps x\n')
        self.assertEqual([e.split(':')[1] for e in errors], [str(len(LISTED.splitlines()) + 1)])


class Rule(unittest.TestCase):

    def test_the_planted_tree_is_clean(self):
        self.assertEqual(planted(), ([], []))

    def test_an_unlisted_edge_in_any_read_form_fails_at_refuse(self):
        for form, (plant, edge) in UNLISTED.items():
            with self.subTest(form):
                errors, warnings = planted(files=dict(FILES, **plant))
                self.assertEqual(warnings, [])
                self.assertEqual([e[:len(edge)] for e in errors], [edge])

    def test_the_root_project_s_own_edge_is_no_module_s(self):
        self.assertEqual(planted(files=dict(FILES, **{ROOT_BUILD: EDGE})), ([], []))

    def test_a_props_reference_to_its_own_project_is_no_edge(self):
        props = '<ProjectReference Include="$(MSBuildThisFileDirectory)Host.csproj" />\n'
        self.assertEqual(planted(files=dict(FILES, **{'node/Host/Directory.Build.props': props})), ([], []))

    def test_an_unlisted_edge_fails_at_refuse_and_only_warns_at_warn(self):
        files = dict(FILES)
        files['worker/app/build.gradle.kts'] += 'implementation(project(":ids"))\n'
        errors, warnings = planted(files=files)
        self.assertEqual(warnings, [])
        self.assertEqual(len(errors), 1, errors)
        self.assertIn('app -> ids: a build edge no deps line lists', errors[0])
        self.assertIn('"deps app | ids"', errors[0])
        errors, warnings = planted(LISTED.replace('deps-stage refuse', 'deps-stage warn'), files)
        self.assertEqual(errors, [])
        self.assertEqual([w.split(':')[0] for w in warnings], ['app -> ids'])

    def test_an_unlisted_probe_or_link_edge_is_an_unlisted_edge(self):
        errors, _ = planted(LISTED.replace('deps ids | api | test-only: the class-init probe\n', '')
                            .replace('deps Ui.Tests | Host.Tests | transitional: compiles its TestSupport; '
                                     'EX-RECORD\n', ''))
        self.assertEqual([e.split(':')[0] for e in errors], ['ids -> api', 'Ui.Tests -> Host.Tests'])

    def test_a_listed_dep_the_build_lost_fails_at_either_stage(self):
        for stage in ('warn', 'refuse'):
            with self.subTest(stage=stage):
                text = LISTED.replace('deps-stage refuse', 'deps-stage ' + stage) + 'deps app | ids\n'
                errors, _ = planted(text)
                self.assertEqual(errors, ['app -> ids: listed, but the build has no such edge (remove the deps line)'])

    def test_a_missing_or_stray_piece_line_and_a_missing_stage_fail(self):
        errors, _ = planted(LISTED.replace('piece Wire\n', '').replace('deps-stage refuse\n', '')
                            + 'piece Gone\n')
        self.assertIn('the lists have no deps-stage warn|refuse line', errors)
        self.assertIn('Wire: no piece line (every Gradle module and C# project has one)', errors)
        self.assertIn('piece Gone: no Gradle module or C# project of that id', errors)

    def test_a_deps_line_is_no_piece_line(self):
        errors, _ = planted(LISTED.replace('piece app\n', ''))
        self.assertEqual(errors, ['app: no piece line (every Gradle module and C# project has one)'])

    def test_a_probe_or_link_edge_needs_a_note(self):
        errors, _ = planted(LISTED.replace(' | test-only: the class-init probe', ''))
        self.assertEqual(errors, ['ids -> api: a probe edge, listed with no note saying what it is'])


# ---- one-language trees through run -----------------------------------------------------------

GRADLE_TABLE = pieces.load({'schema': 1, 'pieces': [
    {'id': 'core', 'group': 'g', 'kind': 'gradle', 'gradle': ':core', 'dir': 'core'},
    {'id': 'app', 'group': 'g', 'kind': 'gradle', 'gradle': ':app', 'dir': 'app'},
    {'id': 'layering', 'group': 'g', 'kind': 'file', 'dir': 'config/layering'},
]})
GRADLE_FILES = {
    'settings.gradle.kts': 'include(":core", ":app")\n',
    'core/build.gradle.kts': 'plugins { java }\n',
    'app/build.gradle.kts': 'dependencies { implementation(project(":core")) }\n',
    'config/layering/lists.txt': 'piece core\npiece app\ndeps app | core\ndeps-stage refuse\n',
}
GRADLE_CONF = {'lists': {'piece': 'layering', 'path': 'lists.txt'}}

DOTNET_TABLE = pieces.load({'schema': 1, 'pieces': [
    {'id': 'Core', 'group': 'n', 'kind': 'dotnet', 'dir': 'src/Core'},
    {'id': 'App', 'group': 'n', 'kind': 'dotnet', 'dir': 'src/App'},
]})
DOTNET_FILES = {
    'src/Core/Core.csproj': proj(),
    'src/App/App.csproj': proj('<ProjectReference Include="../Core/Core.csproj" />'),
    'Directory.Build.props': '<Project></Project>\n',
    'deps.txt': 'piece Core\npiece App\ndeps App | Core\ndeps-stage refuse\n',
}
DOTNET_CONF = {'lists': 'deps.txt'}


class OneLanguageTrees(unittest.TestCase):

    def run_tree(self, table, files, conf):
        t = Tree(files)
        self.addCleanup(t.cleanup)
        return D.run(conf, table, t.files(), t.read())

    def test_a_gradle_only_tree_is_clean_and_an_unlisted_edge_fails(self):
        self.assertEqual(self.run_tree(GRADLE_TABLE, GRADLE_FILES, GRADLE_CONF), ([], []))
        files = dict(GRADLE_FILES, **{'core/build.gradle.kts': 'dependencies { api(project(":app")) }\n'})
        errors, _ = self.run_tree(GRADLE_TABLE, files, GRADLE_CONF)
        self.assertEqual([e.split(':')[0] for e in errors], ['core -> app'])

    def test_a_csproj_only_tree_is_clean_and_an_unlisted_edge_fails(self):
        self.assertEqual(self.run_tree(DOTNET_TABLE, DOTNET_FILES, DOTNET_CONF), ([], []))
        files = dict(DOTNET_FILES, **{'Directory.Build.props':
                                      '<ProjectReference Include="$(MSBuildThisFileDirectory)src/App/App.csproj" />\n'})
        errors, _ = self.run_tree(DOTNET_TABLE, files, DOTNET_CONF)
        self.assertEqual([e.split(':')[0] for e in errors], ['Core -> App'])

    def test_an_unreadable_required_file_is_not_checked(self):
        files = dict(GRADLE_FILES)
        del files['app/build.gradle.kts']
        with self.assertRaisesRegex(D.DepsError, 'app/build.gradle.kts'):
            self.run_tree(GRADLE_TABLE, files, GRADLE_CONF)
        with self.assertRaisesRegex(D.DepsError, 'nope.txt'):
            self.run_tree(DOTNET_TABLE, DOTNET_FILES, {'lists': 'nope.txt'})

    def test_an_optional_file_is_absent_only_when_unlisted(self):
        t = Tree(DOTNET_FILES)
        self.addCleanup(t.cleanup)
        read = t.read()
        self.assertEqual(D.run(DOTNET_CONF, DOTNET_TABLE, t.files() + [ROOT_BUILD], read)[0], [])
        listed = t.files() + ['src/Directory.Build.props']
        with self.assertRaisesRegex(D.DepsError, 'src/Directory.Build.props'):
            D.run(DOTNET_CONF, DOTNET_TABLE, listed, read)

    def test_run_passes_the_probe_and_test_configs_on_the_mixed_tree(self):
        # Without the probe, ids -> api is a listed edge the build lacks; without test_configs,
        # its test-only note contradicts the classInitProbe configuration.
        files = dict(FILES, **{'lists.txt': LISTED})
        conf = {'lists': 'lists.txt', 'probe': PROBE, 'test_configs': ['classInitProbe']}
        self.assertEqual(self.run_tree(TABLE, files, conf), ([], []))

    def test_run_reports_a_tracked_csproj_that_is_no_piece_s(self):
        files = dict(DOTNET_FILES, **{'src/Stray/Stray.csproj': proj()})
        errors, _ = self.run_tree(DOTNET_TABLE, files, DOTNET_CONF)
        self.assertEqual(errors, ["src/Stray/Stray.csproj: a csproj that is no C# piece's <dir>/<id>.csproj (add its "
                                  'piece to the pieces table (.kit.json "pieces"), and its piece and deps lines)'])

    def test_a_lists_entry_naming_an_unknown_piece_is_not_checked(self):
        with self.assertRaisesRegex(D.DepsError, 'ghost'):
            self.run_tree(GRADLE_TABLE, GRADLE_FILES, {'lists': {'piece': 'ghost', 'path': 'lists.txt'}})

    def test_no_deps_section_is_not_checked(self):
        with self.assertRaisesRegex(D.DepsError, '"modules".deps'):
            self.run_tree(GRADLE_TABLE, GRADLE_FILES, None)


# ---- the tool, on a real repository -----------------------------------------------------------

class Tool(unittest.TestCase):

    def setUp(self):
        self.repo = TempRepo()
        self.addCleanup(self.repo.cleanup)
        self.root = self.repo.root
        env = mock.patch.dict(os.environ, fixture_env(), clear=True)
        env.start()
        self.addCleanup(env.stop)
        for rel, text in DOTNET_FILES.items():
            self.repo.write(rel, text)

    def config(self, deps=DOTNET_CONF):
        sections = {'pieces': DOTNET_TABLE.data}
        if deps:
            sections['modules'] = {'deps': deps}
        self.repo.write('.kit.json', json.dumps(sections))
        self.repo.git('add', '-A')

    def cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(['-C', self.root] + list(argv))
        return code, out.getvalue()

    def test_tree_files_lists_tracked_files_only_when_asked(self):
        self.config()
        self.repo.write('src/Stray/Stray.csproj', proj())
        self.assertIn('src/Stray/Stray.csproj', C.tree_files(self.root))
        tracked = C.tree_files(self.root, untracked=False)
        self.assertNotIn('src/Stray/Stray.csproj', tracked)
        self.assertIn('src/App/App.csproj', tracked)

    def test_exit_0_clean_and_an_untracked_csproj_is_not_counted(self):
        self.config()
        self.repo.write('src/Stray/Stray.csproj', proj())
        code, out = self.cli()
        self.assertEqual(code, 0, out)
        self.assertIn('module_deps: OK (2 pieces, 0 warnings)', out)

    def test_exit_1_on_an_error_and_warnings_are_prefixed(self):
        self.repo.write('deps.txt', 'piece Core\npiece App\ndeps Core | App\ndeps-stage warn\n')
        self.config()
        code, out = self.cli()
        self.assertEqual(code, 1, out)
        self.assertIn('module_deps: WARN  App -> Core: a build edge no deps line lists', out)
        self.assertIn('module_deps: ERROR  Core -> App: listed, but the build has no such edge', out)
        self.assertIn('module_deps: FAIL (1 errors, 1 warnings)', out)

    def test_exit_0_when_an_unlisted_edge_only_warns(self):
        self.repo.write('deps.txt', 'piece Core\npiece App\ndeps-stage warn\n')
        self.config()
        code, out = self.cli()
        self.assertEqual(code, 0, out)
        self.assertIn('module_deps: WARN  App -> Core: a build edge no deps line lists', out)
        self.assertNotIn('module_deps: ERROR', out)
        self.assertIn('module_deps: OK (2 pieces, 1 warnings)', out)

    def test_exit_2_when_not_checked(self):
        self.config(deps=None)
        code, out = self.cli()
        self.assertEqual(code, 2, out)
        self.assertIn('module_deps: NOT CHECKED: ', out)


if __name__ == '__main__':
    unittest.main()
