"""The home fence over the plugin refresh's account folders (docs/test-tools.md "Home fence"): with
no home or folders given, a lookup refuses the fenced home instead of listing the real ~/.claude*
folders and reading the machine config."""
import unittest

from kitlib.pluginsource import state as plugin_state
from kitlib.config import user
from kitlib.launcher import accounts
from tests.home import fence_decoy
from tests.pluginsource import FakeProc, Kit


class AccountFoldersFenceTest(unittest.TestCase):
    def test_no_home_is_refused_an_explicit_home_passes(self):
        k = Kit(self)
        a, b = k.folders('.claude', '.claude-two')
        fence_decoy(self)
        with self.assertRaises(user.HomeFenced):
            accounts.account_folders()
        with self.assertRaises(user.HomeFenced):
            accounts.is_default(a)
        with self.assertRaises(user.HomeFenced):
            accounts.Runner(claude='claude.cmd', run_proc=FakeProc()).run(['plugin', 'list'], a)
        self.assertEqual(accounts.account_folders(k.home), [a, b])
        self.assertTrue(accounts.is_default(a, k.home))


class MarketplaceFenceTest(unittest.TestCase):
    """The incident (once pm_start's plugin check, now the hub machine-check job's marketplace
    check): the marketplace paths with folders left None."""

    def setUp(self):
        self.k = Kit(self)
        (self.two,) = self.k.folders('.claude-two')
        fence_decoy(self)

    def test_marketplace_mismatches_without_folders_is_refused(self):
        with self.assertRaises(user.HomeFenced):
            plugin_state.marketplace_mismatches(self.k.root)
        self.assertIsInstance(plugin_state.marketplace_mismatches(self.k.root, folders=[self.two]), list)


if __name__ == '__main__':
    unittest.main()
