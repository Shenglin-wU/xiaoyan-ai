"""Windows desktop control runtime.

Built on the Win32 API via ctypes (no third-party dependency): window
enumeration, foreground/focus, app launch, keyboard input (SendInput) and
control-text read/write (WM_GETTEXT / WM_SETTEXT) for honest verification.

Channel priority (開發指令 §2): UI Automation → native app interface →
keyboard shortcut → vision → coordinate click. This runtime currently provides
the window + keyboard + control-text channels; full UIA element-tree click and
coordinate vision are staged (registered but not exposed) until a backend is
wired and integration-proven on a real machine.
"""
