from scripts import stt_fault_injection


def test_fault_injection_classifies_and_short_circuits_without_network_wait():
    report = stt_fault_injection.run(samples=5)
    assert report["scenarios"]["401"]["reason"] == "unauthorized"
    assert report["scenarios"]["429"]["reason"] == "rate_limited"
    assert report["scenarios"]["timeout_exception"]["reason"] == "timeout"
    assert report["scenarios"]["500"]["reason"] == "service_unavailable"
    assert report["scenarios"]["open_circuit"]["reason"] == "circuit_open"
    assert report["scenarios"]["open_circuit"]["p95_ms"] < 100.0
