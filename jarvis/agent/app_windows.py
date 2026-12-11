"""Find and present the requested application's window on Windows."""

import ctypes
from ctypes import wintypes
from pathlib import PureWindowsPath
import re
from time import monotonic, sleep


PROCESS_NAMES = {
    'calculator': {'calc', 'calculatorapp'},
    'file explorer': {'explorer'},
    'google chrome': {'chrome'},
    'microsoft edge': {'msedge'},
    'visual studio code': {'code'},
}


def app_name(value):
    return re.sub(r'[^\w]+', '', value.casefold())


class AppWindows:
    def __init__(self):
        self.user = ctypes.WinDLL('user32')
        self.kernel = ctypes.WinDLL('kernel32')
        self.dwm = ctypes.WinDLL('dwmapi')
        hwnd = wintypes.HWND
        self.callback = ctypes.WINFUNCTYPE(wintypes.BOOL, hwnd, wintypes.LPARAM)
        signatures = [
            (self.user.EnumWindows, [self.callback, wintypes.LPARAM], wintypes.BOOL),
            (self.user.GetWindowTextW, [hwnd, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int),
            (self.user.GetClassNameW, [hwnd, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int),
            (self.user.GetWindowThreadProcessId, [hwnd, ctypes.POINTER(wintypes.DWORD)], wintypes.DWORD),
            (self.user.IsWindowVisible, [hwnd], wintypes.BOOL),
            (self.user.IsIconic, [hwnd], wintypes.BOOL),
            (self.user.ShowWindowAsync, [hwnd, ctypes.c_int], wintypes.BOOL),
            (self.user.SetForegroundWindow, [hwnd], wintypes.BOOL),
            (self.user.GetForegroundWindow, [], hwnd),
            (self.user.GetWindow, [hwnd, wintypes.UINT], hwnd),
            (self.user.GetWindowLongW, [hwnd, ctypes.c_int], wintypes.LONG),
            (self.user.SetWindowPos, [hwnd, hwnd, *([ctypes.c_int] * 4), wintypes.UINT], wintypes.BOOL),
            (self.kernel.OpenProcess, [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE),
            (self.kernel.CloseHandle, [wintypes.HANDLE], wintypes.BOOL),
            (self.kernel.QueryFullProcessImageNameW,
             [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)], wintypes.BOOL),
            (self.kernel.GetApplicationUserModelId,
             [wintypes.HANDLE, ctypes.POINTER(wintypes.UINT), wintypes.LPWSTR], wintypes.LONG),
            (self.dwm.DwmGetWindowAttribute,
             [hwnd, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD], wintypes.LONG),
        ]
        for function, args, result in signatures:
            function.argtypes = args
            function.restype = result

    def _process_identity(self, pid):
        process = self.kernel.OpenProcess(0x1000, False, pid)
        if not process:
            return '', ''
        try:
            path = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(len(path))
            self.kernel.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(size))
            app_id = ctypes.create_unicode_buffer(256)
            length = wintypes.UINT(len(app_id))
            self.kernel.GetApplicationUserModelId(process, ctypes.byref(length), app_id)
            return PureWindowsPath(path.value).stem.casefold(), app_id.value.casefold()
        finally:
            self.kernel.CloseHandle(process)

    def find(self, label, app_id=None, executable=None, launched_pid=None):
        name = label.casefold()
        expected = {app_name(label), *PROCESS_NAMES.get(name, ())}
        if executable:
            expected.add(app_name(PureWindowsPath(executable).stem))
        matches = []
        identities = {}

        @self.callback
        def visit(window, _):
            if not self.user.IsWindowVisible(window):
                return True
            cloaked = wintypes.DWORD()
            self.dwm.DwmGetWindowAttribute(window, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
            if cloaked.value:
                return True
            title = ctypes.create_unicode_buffer(512)
            if not self.user.GetWindowTextW(window, title, len(title)):
                return True
            if name == 'file explorer':
                window_class = ctypes.create_unicode_buffer(64)
                self.user.GetClassNameW(window, window_class, len(window_class))
                if window_class.value not in ('CabinetWClass', 'ExploreWClass'):
                    return True
            pid = wintypes.DWORD()
            self.user.GetWindowThreadProcessId(window, ctypes.byref(pid))
            if pid.value not in identities:
                identities[pid.value] = self._process_identity(pid.value)
            process, identity = identities[pid.value]
            shown = title.value.casefold().strip()
            if (launched_pid and pid.value == launched_pid) or (app_id and app_id.casefold() == identity):
                matches.append((2, window))
            elif app_name(process) in expected or shown == name or any(
                shown.endswith(separator + name) for separator in (' - ', ' — ', ' – ', ' · ', ' | ')
            ):
                matches.append((1, window))
            return True

        self.user.EnumWindows(visit, 0)
        return max(matches, key=lambda item: item[0])[1] if matches else None

    def is_in_front(self, window):
        if not self.user.IsWindowVisible(window) or self.user.IsIconic(window):
            return False
        foreground = self.user.GetForegroundWindow()
        if not foreground or foreground == window:
            return True
        for _ in range(512):
            window = self.user.GetWindow(window, 3)  # GW_HWNDPREV
            if not window:
                return True
            if window == foreground:
                return False
        return False

    def _position(self, window, after):
        # SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE | SWP_SHOWWINDOW
        return self.user.SetWindowPos(window, after, 0, 0, 0, 0, 0x53)

    def present(self, window):
        if self.user.IsIconic(window):
            self.user.ShowWindowAsync(window, 9)  # SW_RESTORE
        self.user.SetForegroundWindow(window)
        for _ in range(4):
            if self.is_in_front(window):
                return 'foreground'
            sleep(.04)
        # Keep keyboard focus where it is if Windows denies activation.
        self._position(window, None)  # HWND_TOP
        if not self.is_in_front(window) and not self.user.GetWindowLongW(window, -20) & 0x8:
            # Restore ordinary z-order after temporarily raising the window.
            if self._position(window, -1):  # HWND_TOPMOST
                self._position(window, -2)  # HWND_NOTOPMOST
        if self.is_in_front(window):
            return 'foreground'
        if self.user.IsWindowVisible(window) and not self.user.IsIconic(window):
            return 'visible'
        return 'pending'

    def wait(self, label, app_id=None, executable=None, launched_pid=None, timeout=4):
        deadline = monotonic() + timeout
        while True:
            window = self.find(label, app_id, executable, launched_pid)
            if window or monotonic() >= deadline:
                return window
            sleep(.15)
