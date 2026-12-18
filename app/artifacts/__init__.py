"""Unified Artifact system (開發指令 Phase 2 / Slice 4B).

Task results — images, screenshots, files, pdf/docx/xlsx/csv, zip, audio, urls,
tables, reports — are returned as Artifacts (id + metadata + short-lived
download/preview URL), NEVER as base64 in a tool result or chat JSON (§七.1-3).
The same store backs desktop + mobile delivery; sensitive artifacts get no public
URL and honor a device allow-list.
"""
