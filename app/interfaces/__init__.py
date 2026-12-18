"""Interface layer (§14) — decouples input/output modality (text now, voice
later) from the Agent Core. The core never depends on a microphone or TTS; it
consumes a normalized InboundMessage. The reply side is NOT here: the router
attaches display_text / speakable_text to the envelope and the voice channel
renders them, so the output adapters were an abstraction nothing ever called
and have been removed rather than left looking load-bearing.
"""
