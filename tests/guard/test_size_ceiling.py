"""A size ceiling per kitlib/guard module, and for the guard as a whole (docs/guard-core.md "Size ceilings").

The rules it enforces: the builder size line (about 1,500 lines of non-test code per file) and the
owner's ruling of 2026-10-17 (minimal guard v2, docs/guard-core.md "Size ceilings"). The guard grew from about 14.4k
to 18.4k lines after that ruling, so growth is a deliberate edit: CEILINGS below is the one list.

Fails when
  - a module is longer than its ceiling (raise it only with a reason the review reads);
  - a module has no entry in CEILINGS (a new file names its ceiling);
  - an entry names no module (a moved or deleted file takes its entry out);
  - a ceiling is more than 5% above the module's count (SLACK_PERCENT: ceiling * 100 <= lines * 105),
    so a cut or a split lowers its ceiling in the same commit;
  - the guard's total passes TOTAL_CEILING.
Lines are len(text.splitlines()); a blank line and a comment count."""
import os
import unittest

GUARD = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                     'kitlib', 'guard')
SLACK_PERCENT = 5
# raised for judging a git write after a cd that may fail or may not run in every folder it may run in: cdfail.py,
# cdtrack.track's other folders (the cd block moved out of shell.py), commands_git.alt_dirs and the git rules'
# judging in each (rules_gitjail.git_place, git_named_refusal); raised for design-first (design_first.py, split out
# of rules_edit.py), then lowered by 79 as it came to read the record's design approval alone: the kit-design-review
# pointer, its pass record, the design-record rule (rules_edit.py) and the review reader decide() handed the rules
# (context.py, rules.py) went; raised for the PowerShell dot split, smart quotes and python's value options (one copy);
# lowered by 71 as python's command line came to one reader (commands.py_program) and the other six went; raised for
# pack repos (plugin_packs): jail.pack_tops and pack_top, kit-git's and worktree_new's pack arms, write_jail's tool_checkout
TOTAL_CEILING = 18904
CEILINGS = {
    '__init__.py': 21,
    'backlogrole.py': 1060,   # the own-pull and --as worktree reads went; py_module, c_code, reads_stdin read py_program
    'cdfail.py': 87,
    'cdtrack.py': 282,
    'commands.py': 808,     # python's option facts and py_program, the one reader of a python command line
    'commands_env.py': 302,
    'commands_git.py': 169,
    'commands_nested.py': 616,
    'context.py': 596,
    'delegfile.py': 579,
    'design_first.py': 54,    # the design-first rule, out of rules_edit.py: it reads the record's approval alone
    'fallback.py': 537,     # named_text: NAMED matched with PowerShell's smart quotes dropped
    'gaterole.py': 89,
    'hub.py': 407,
    'jail.py': 432,           # repo groups and pack repos: group_tops, member, group_repo on tops, pack_tops, pack_top
    'mcpcheckout.py': 78,     # kit-mcp-grant's checkout arm; kit-git's GIT kind, kit-coord worktree_new's pack arm
    'modes.py': 87,
    'paths.py': 154,
    'place.py': 360,
    'prepush.py': 582,
    'refusal_log.py': 215,    # a backlog-role line carries its command and Instead, masked (TEXT_RULES)
    'rolepolicy.py': 641,     # kit-mcp-grant (kit_grant); _python_opts reads py_program, its option copy went
    'rules.py': 735,
    'rules_base.py': 527,     # ps_native_argv, ps_nest_unsure, ps_split_words: how PowerShell 5.1 hands python its words
    'rules_edit.py': 1152,    # write_jail's tool_checkout: a kit tool's -C reaches no pack worktree
    'rules_gitcommit.py': 413,
    'rules_gitcore.py': 641,
    'rules_gitjail.py': 335,  # git that changes a checkout reaches a pack worktree (sibling with packs)
    'rules_gitread.py': 504,
    'rules_gitref.py': 1310,
    'rules_net.py': 429,
    'rules_owner.py': 733,    # hub_run_verb reads a PowerShell python run as written, split at a dot and as 5.1 hands it on
    'rules_push.py': 412,     # the interpreter word of a hint (kitroot.python())
    'rules_run.py': 799,
    'rules_tools.py': 609,    # py_program moved to commands.py
    'rules_write.py': 890,    # _write_from passes tool_checkout for a kit tool's -C; find -exec keeps the default
    'shell.py': 1311,          # ps_dot_split and the smart quote flags (PowerShell reads them as quotes)
}


def counts():
    out = {}
    for name in sorted(os.listdir(GUARD)):
        if name.endswith('.py'):
            with open(os.path.join(GUARD, name), encoding='utf-8') as f:
                out[name] = len(f.read().splitlines())
    return out


class SizeCeilingTests(unittest.TestCase):
    def test_no_module_passes_its_ceiling(self):
        over = ['%s: %d lines, ceiling %d' % (n, c, CEILINGS[n])
                for n, c in counts().items() if n in CEILINGS and c > CEILINGS[n]]
        self.assertEqual(over, [], 'a guard module grew past its ceiling (tests/guard/test_size_ceiling.py)')

    def test_every_module_has_a_ceiling(self):
        self.assertEqual(sorted(set(counts()) - set(CEILINGS)), [],
                         'a guard module has no entry in CEILINGS')

    def test_every_ceiling_names_a_module(self):
        self.assertEqual(sorted(set(CEILINGS) - set(counts())), [],
                         'CEILINGS names a module that is gone')

    def test_ceilings_stay_within_the_slack(self):
        loose = ['%s: %d lines, ceiling %d' % (n, c, CEILINGS[n])
                 for n, c in counts().items() if n in CEILINGS and CEILINGS[n] * 100 > c * (100 + SLACK_PERCENT)]
        self.assertEqual(loose, [], 'lower the ceiling to within %d%% of the count' % SLACK_PERCENT)

    def test_the_guard_total_stays_under_its_ceiling(self):
        total = sum(counts().values())
        self.assertLessEqual(total, TOTAL_CEILING)
        self.assertLessEqual(TOTAL_CEILING * 100, total * (100 + SLACK_PERCENT),
                             'lower TOTAL_CEILING to within %d%% of the total' % SLACK_PERCENT)


if __name__ == '__main__':
    unittest.main()
