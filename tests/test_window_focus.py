import unittest

from window_focus import WindowFocusError, focus_trackmania


class FakeClock:
    def __init__(self): self.now = 0.0
    def clock(self): return self.now
    def sleep(self, seconds): self.now += seconds


class FakeKernel32:
    def GetCurrentThreadId(self): return 30
    def GetLastError(self): return 5


class FakeUser32:
    def __init__(self, valid=True, pid=77, foreground=10, focus_succeeds=True):
        self.valid = valid
        self.pid = pid
        self.foreground = foreground
        self.focus_succeeds = focus_succeeds
        self.set_calls = 0
        self.attach_calls = 0
        self.show_calls = 0
        self.iconic = False

    def IsWindow(self, hwnd): return self.valid
    def GetWindowThreadProcessId(self, hwnd, pid_ptr):
        if pid_ptr is not None: pid_ptr._obj.value = self.pid
        return 20 if hwnd == 99 else 10
    def GetForegroundWindow(self): return self.foreground
    def IsIconic(self, hwnd): return self.iconic
    def ShowWindow(self, hwnd, command):
        self.show_calls += 1
        self.iconic = False
        return True
    def SetForegroundWindow(self, hwnd):
        self.set_calls += 1
        if self.focus_succeeds: self.foreground = hwnd
        return self.focus_succeeds
    def AttachThreadInput(self, first, second, attach):
        self.attach_calls += 1
        return True
    def BringWindowToTop(self, hwnd): return True
    def SetActiveWindow(self, hwnd): return hwnd


class WindowFocusTests(unittest.TestCase):
    def call(self, user32, timeout=0.2):
        clock = FakeClock()
        return focus_trackmania(
            99, 77, timeout, clock.clock, clock.sleep, user32, FakeKernel32()
        )

    def test_already_foreground(self):
        user32 = FakeUser32(foreground=99)
        self.assertTrue(self.call(user32))
        self.assertEqual(user32.set_calls, 0)
        self.assertEqual(user32.attach_calls, 0)

    def test_normal_focus_success_is_verified(self):
        user32 = FakeUser32()
        self.assertFalse(self.call(user32))
        self.assertEqual(user32.foreground, 99)

    def test_destroyed_hwnd_is_rejected(self):
        with self.assertRaisesRegex(WindowFocusError, "no longer valid"):
            self.call(FakeUser32(valid=False))

    def test_wrong_process_is_rejected(self):
        with self.assertRaisesRegex(WindowFocusError, "ownership changed"):
            self.call(FakeUser32(pid=88))

    def test_timeout_fails_closed(self):
        with self.assertRaisesRegex(
            WindowFocusError,
            "attempts=.*set_foreground_succeeded=False.*attach_thread_input_attempted=True",
        ):
            self.call(FakeUser32(focus_succeeds=False), timeout=0.1)

    def test_trackmania_becomes_foreground_naturally_during_retry(self):
        class NaturalFocus(FakeUser32):
            def __init__(self):
                super().__init__(focus_succeeds=False)
                self.get_calls = 0
            def GetForegroundWindow(self):
                self.get_calls += 1
                if self.get_calls >= 3: self.foreground = 99
                return self.foreground
        self.assertFalse(self.call(NaturalFocus()))

    def test_attach_thread_fallback_succeeds(self):
        class Fallback(FakeUser32):
            def __init__(self):
                super().__init__(focus_succeeds=False)
                self.attached = False
            def AttachThreadInput(self, first, second, attach):
                self.attach_calls += 1
                self.attached = attach
                return True
            def SetForegroundWindow(self, hwnd):
                self.set_calls += 1
                if self.attached:
                    self.foreground = hwnd
                    return True
                return False
        user32 = Fallback()
        self.assertFalse(self.call(user32))
        self.assertGreater(user32.attach_calls, 0)

    def test_transient_failures_retry(self):
        class ThirdAttempt(FakeUser32):
            def __init__(self): super().__init__(focus_succeeds=False)
            def AttachThreadInput(self, first, second, attach):
                self.attach_calls += 1
                return False
            def SetForegroundWindow(self, hwnd):
                self.set_calls += 1
                if self.set_calls >= 3:
                    self.foreground = hwnd
                    return True
                return False
        user32 = ThirdAttempt()
        self.assertFalse(self.call(user32, timeout=0.3))
        self.assertGreaterEqual(user32.set_calls, 3)

    def test_minimized_window_is_restored(self):
        user32 = FakeUser32()
        user32.iconic = True
        self.assertFalse(self.call(user32))
        self.assertEqual(user32.show_calls, 1)

    def test_timeout_uses_monotonic_deadline_and_bounded_sleeps(self):
        clock = FakeClock()
        user32 = FakeUser32(focus_succeeds=False)
        with self.assertRaises(WindowFocusError):
            focus_trackmania(
                99, 77, 0.2, clock.clock, clock.sleep, user32,
                FakeKernel32(), retry_interval_seconds=0.075,
            )
        self.assertGreaterEqual(clock.now, 0.2)
        self.assertLess(clock.now, 0.276)


if __name__ == "__main__":
    unittest.main()
