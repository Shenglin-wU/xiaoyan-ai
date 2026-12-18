"""Unified LLM provider HTTP / TLS layer (賈維斯化 §二).

All LLM SDKs (Anthropic / OpenAI / …) must build their HTTP client through
`http_client_factory` so TLS trust is consistent and the Avast/corporate-MITM
certificate problem is fixed by trusting the WINDOWS system cert store — never by
disabling verification. `connectivity_probe` + `provider_health` give an honest,
diagnosable brain-connection status surfaced at /api/status.
"""
