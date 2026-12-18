"""Starting, stopping and registering 小言 on Windows - before any package is installed.

Everything here runs on the bundled Python alone (standard library + ctypes): it is what
builds the environment the rest of 小言 needs, so it cannot depend on that environment.

Why Python and not a script host (2026-11-20): the launcher used to be a VBScript that
started a hidden PowerShell with `-ExecutionPolicy Bypass`, which then downloaded and
ran installers, created a logon task and killed processes by command line. That chain
(wscript -> hidden powershell -> bypass -> download -> persistence) is exactly what
behaviour-based antivirus programs are built to stop, and some users' antivirus
blocked 小言 although the installer was signed. The bundled pythonw.exe is signed by
the Python Software Foundation and does the same work in the open.
"""
