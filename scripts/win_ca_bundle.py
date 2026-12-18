"""Write a CA bundle PEM from the Windows system cert store (ROOT + CA).

The launchers point pip at this via PIP_CERT so pip trusts corporate / anti-virus
(e.g. Avast) MITM roots that the OS already trusts -- WITHOUT --trusted-host and
WITHOUT disabling TLS verification. Stdlib only, runs on the system Python before
the venv exists.

Usage:  python scripts/win_ca_bundle.py <output.pem>
Exit 0 + writes the file on success; exit 1 otherwise (caller falls back).
"""

from __future__ import annotations

import ssl
import sys


def build(out_path: str) -> int:
    if sys.platform != "win32":
        return 1
    pems = []
    for store in ("ROOT", "CA"):
        try:
            for cert, enc, _trust in ssl.enum_certificates(store):
                if enc == "x509_asn":
                    try:
                        pems.append(ssl.DER_cert_to_PEM_cert(cert))
                    except Exception:  # noqa: BLE001
                        pass
        except Exception:  # noqa: BLE001
            pass
    if not pems:
        return 1
    try:
        with open(out_path, "w", encoding="ascii") as f:
            f.write("\n".join(pems))
    except Exception:  # noqa: BLE001
        return 1
    sys.stderr.write(f"win_ca_bundle: wrote {len(pems)} certs to {out_path}\n")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.stderr.write("usage: win_ca_bundle.py <output.pem>\n")
        raise SystemExit(2)
    raise SystemExit(build(sys.argv[1]))
