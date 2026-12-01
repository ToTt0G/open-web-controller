import datetime as dt

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from owc import net

IP = "192.168.1.42"


def make_pair(days=60, name="*.local-ip.sh"):
    key = ec.generate_private_key(ec.SECP256R1())
    subj = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (
        x509.CertificateBuilder().subject_name(subj).issuer_name(subj).public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=days))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
        .sign(key, hashes.SHA256())
    )
    key_pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
    return cert.public_bytes(serialization.Encoding.PEM), key_pem


def fake_fetch(pair):
    def fetch(url, timeout):
        assert timeout <= 5.0
        return pair[0] if url.endswith(".pem") else pair[1]
    return fetch


@pytest.fixture(autouse=True)
def _trust_test_certs(monkeypatch):
    """These self-signed test pairs can't pass the real chain check (covered in test_review2)."""
    monkeypatch.setattr(net, "verify_trusted_chain", lambda *a, **k: None)


def failing_fetch(url, timeout):
    raise OSError("offline")


def test_hostname():
    assert net.localip_hostname(IP) == "192-168-1-42.local-ip.sh"


def test_auto_trusted_when_download_and_dns_ok(tmp_path):
    plan = net.plan_tls("auto", str(tmp_path), IP, fetch=fake_fetch(make_pair()),
                        resolver=lambda h, ip, t: h == "192-168-1-42.local-ip.sh" and ip == IP)
    assert plan.mode == "trusted" and plan.https
    assert plan.urls(IP, 5000) == ("https://192-168-1-42.local-ip.sh:5000", "http://192.168.1.42:5001")
    assert (tmp_path / "local-ip.sh" / "server.pem").exists()


def test_auto_falls_back_to_http_when_dns_rebinding_blocks(tmp_path):
    plan = net.plan_tls("auto", str(tmp_path), IP, fetch=fake_fetch(make_pair()), resolver=lambda *a: False)
    assert plan.mode == "http" and not plan.https
    assert plan.urls(IP, 5000) == ("http://192.168.1.42:5000", None)
    assert "does not resolve" in plan.warnings[0]


def test_auto_falls_back_to_http_when_offline_without_cache(tmp_path):
    plan = net.plan_tls("auto", str(tmp_path), IP, fetch=failing_fetch, resolver=lambda *a: True)
    assert plan.mode == "http"


def test_offline_reuses_valid_cache(tmp_path):
    net.plan_tls("auto", str(tmp_path), IP, fetch=fake_fetch(make_pair(days=10)), resolver=lambda *a: True)
    # 10 days left -> refresh attempted, fails, cache still valid -> trusted
    plan = net.plan_tls("auto", str(tmp_path), IP, fetch=failing_fetch, resolver=lambda *a: True)
    assert plan.mode == "trusted"


def test_fresh_cache_skips_download(tmp_path):
    net.plan_tls("auto", str(tmp_path), IP, fetch=fake_fetch(make_pair()), resolver=lambda *a: True)

    def boom(url, timeout):
        pytest.fail("should not download")

    assert net.plan_tls("auto", str(tmp_path), IP, fetch=boom, resolver=lambda *a: True).mode == "trusted"


@pytest.mark.parametrize("pair", [make_pair(name="example.com"), (make_pair()[0], make_pair()[1]),
                                  (b"garbage", b"junk")])
def test_rejects_bad_or_mismatched_downloads(tmp_path, pair):
    plan = net.plan_tls("auto", str(tmp_path), IP, fetch=fake_fetch(pair), resolver=lambda *a: True)
    assert plan.mode == "http"


def test_no_lan_ip_means_http(tmp_path):
    plan = net.plan_tls("auto", str(tmp_path), "127.0.0.1", fetch=failing_fetch, resolver=lambda *a: True)
    assert plan.mode == "http"


def test_explicit_modes(tmp_path):
    assert net.plan_tls("http", str(tmp_path), IP).mode == "http"
    ss = net.plan_tls("selfsigned", str(tmp_path / "c"), IP)
    assert ss.mode == "selfsigned" and ss.urls(IP, 5000)[0] == "https://192.168.1.42:5000"
    cert, key = ss.ssl_context
    custom = net.plan_tls("custom", str(tmp_path), IP, cert=cert, key=key)
    assert custom.mode == "custom" and custom.ssl_context == (cert, key)
    missing = net.plan_tls("custom", str(tmp_path), IP, cert="nope.pem", key="nope.key")
    assert missing.mode == "http" and missing.warnings


def test_connection_info_exposed(tmp_path):
    from owc.server import create_app

    app, _ = create_app(join_url="https://192-168-1-42.local-ip.sh:5000", fallback_url="http://192.168.1.42:5001",
                        tls_mode="trusted", port=5000, https=True, public_ip=IP)
    data = app.test_client().get("/status").get_json()
    assert data["join_url"] == "https://192-168-1-42.local-ip.sh:5000"
    assert data["fallback_url"] == "http://192.168.1.42:5001"
    assert data["tls_mode"] == "trusted" and data["secure_join"] is True
    http = app.test_client()
    assert http.get("/lobby/qr-fallback.png").status_code == 200
    with app.test_request_context("/"):
        ctx = {}
        for fn in app.template_context_processors[None]:
            ctx.update(fn())
    assert ctx["secure_join"] is True and ctx["tls_mode"] == "trusted"


def test_cert_cache_survives_a_briefly_locked_file_on_windows(tmp_path, monkeypatch):
    """Antivirus/indexer locks on a just-written file must not drop trusted mode to HTTP."""
    real_replace, calls = net.os.replace, {"n": 0}

    def flaky_replace(src, dst):
        calls["n"] += 1
        if calls["n"] <= 3:
            raise PermissionError(13, "The process cannot access the file because it is being used")
        real_replace(src, dst)

    monkeypatch.setattr(net.os, "replace", flaky_replace)
    monkeypatch.setattr(net.time, "sleep", lambda s: None)
    plan = net.plan_tls("auto", str(tmp_path), IP, fetch=fake_fetch(make_pair()), resolver=lambda *a: True)
    assert plan.mode == "trusted"
    assert calls["n"] >= 5
