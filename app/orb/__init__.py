"""小言桌面對話球 — a JARVIS-style floating orb (Tkinter, stdlib-only, no heavy GUI deps).

A UI CLIENT, not a second agent core: the orb talks to the ONE mainline over HTTP
(`POST /api/chat` on the local 小言 server). It never owns a loop/registry/runtime.
Run with `python -m app.orb` (the launcher starts the server + the orb together).
"""
