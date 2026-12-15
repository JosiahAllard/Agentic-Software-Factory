"""kitlib.platform.windows.foreground, live: the two reads answer in their shape. Nothing here
shows a window."""
import unittest

from tests.platforms import windows_only


@windows_only("the foreground probe reads the Windows shell")
class Foreground(unittest.TestCase):
    def test_the_notification_state_is_a_quns_value_or_none(self):
        from kitlib.platform.windows import foreground
        q = foreground.notification_state()
        self.assertTrue(q is None or 1 <= q <= 7, q)

    def test_the_foreground_exe_is_a_name_or_none(self):
        from kitlib.platform.windows import foreground
        exe = foreground.foreground_exe()
        self.assertTrue(exe is None or (isinstance(exe, str) and "\\" not in exe), exe)


if __name__ == "__main__":
    unittest.main()
