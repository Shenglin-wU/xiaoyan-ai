"""Pluggable TTS providers (開發指令 §五).

Priority: CosyVoice → GPT-SoVITS → Windows SAPI (fallback). The Windows SAPI
fallback is NEVER removed — it is the always-available offline voice when no
high-quality neural backend / GPU is present. Selection lives in
`app.voice.tts_provider_registry`.
"""
