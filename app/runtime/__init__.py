"""24/7 runtime: supervisor, heartbeat, lifecycle, service-manager, tray
(開發指令 Phase 1 / Slice 4A).

The Agent Core is unchanged — this package keeps it alive in the background and
reports an honest, single source of truth for the service state that the desktop
UI, the system tray and (later) the mobile client all read. It NEVER creates a
second agent loop, interrupt channel or cancellation token.
"""
