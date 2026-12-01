"""Networking + TLS helpers: LAN IP discovery, free ports, self-signed / mkcert certificates."""

from __future__ import annotations

import datetime as dt
import ipaddress
import logging
import os
import shutil
import socket
import subprocess
import threading
import time
from dataclasses import dataclass, field

log = logging.getLogger("owc.net")


def _is_lan_ip(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return addr.version == 4 and not (addr.is_loopback or addr.is_link_local or addr.is_unspecified)


def get_local_ip() -> str:
    """Best-effort LAN IPv4 of this machine. Works offline; never raises.

    Order: OWC_PUBLIC_IP env override -> UDP "connect" trick (no packets sent) to a
    public and then a private address -> hostname resolution -> 127.0.0.1.
    """
    override = os.environ.get("OWC_PUBLIC_IP", "").strip()
    if override:
        return override
    for target in ("8.8.8.8", "10.255.255.255", "192.168.255.255"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.settimeout(0.2)
                s.connect((target, 80))
                ip = s.getsockname()[0]
                if _is_lan_ip(ip):
                    return ip
        except OSError:
            continue
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if _is_lan_ip(ip):
                return ip
    except OSError:
        pass
    return "127.0.0.1"


def port_is_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if os.name != "nt":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host if host not in ("", "0.0.0.0") else "0.0.0.0", port))
            return True
        except OSError:
            return False


def find_free_port(host: str, start: int, attempts: int = 20) -> int | None:
    for port in range(start, min(start + attempts, 65536)):
        if port_is_free(host, port):
            return port
    return None


# ------------------------------------------------------------------ certificates
def get_mkcert_ca_path() -> str | None:
    """Return mkcert's rootCA.pem path if mkcert is installed and has a CA."""
    exe = shutil.which("mkcert")
    if not exe:
        return None
    try:
        res = subprocess.run([exe, "-CAROOT"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    path = os.path.join(res.stdout.strip(), "rootCA.pem")
    return path if os.path.exists(path) else None


def _cert_is_usable(cert_file: str, key_file: str, ip: str) -> bool:
    """True if an existing cert covers `ip` + localhost and is valid for > 30 days."""
    if not (os.path.exists(cert_file) and os.path.exists(key_file)):
        return False
    try:
        from cryptography import x509

        with open(cert_file, "rb") as f:
            cert = x509.load_pem_x509_certificate(f.read())
        try:
            not_after = cert.not_valid_after_utc
        except AttributeError:  # cryptography < 42
            not_after = cert.not_valid_after.replace(tzinfo=dt.timezone.utc)
        if not_after - dt.datetime.now(dt.timezone.utc) < dt.timedelta(days=30):
            return False
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        ips = {str(a) for a in san.get_values_for_type(x509.IPAddress)}
        names = set(san.get_values_for_type(x509.DNSName))
        return "localhost" in names and (ip in ips or not _is_lan_ip(ip))
    except Exception:
        return False


def _mkcert(cert_file: str, key_file: str, ip: str) -> bool:
    exe = shutil.which("mkcert")
    if not exe or not get_mkcert_ca_path():
        return False
    try:
        res = subprocess.run(
            [exe, "-cert-file", cert_file, "-key-file", key_file, "localhost", "127.0.0.1", ip],
            capture_output=True, text=True, timeout=30,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _self_signed(cert_file: str, key_file: str, ip: str) -> None:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Open Web Controller"),
        x509.NameAttribute(NameOID.COMMON_NAME, ip if _is_lan_ip(ip) else "localhost"),
    ])
    alt = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    if _is_lan_ip(ip):
        alt.append(x509.IPAddress(ipaddress.ip_address(ip)))
    now = dt.datetime.now(dt.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        # 397 days: the maximum browsers (Safari/Chrome) accept for leaf certificates.
        .not_valid_after(now + dt.timedelta(days=397))
        .add_extension(x509.SubjectAlternativeName(alt), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(key, hashes.SHA256())
    )
    with open(key_file, "wb") as f:
        f.write(key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        ))
    with open(cert_file, "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))


def ensure_certificate(cert_dir: str, ip: str) -> tuple[tuple[str, str] | None, str]:
    """Make sure a usable cert exists. Returns ((cert, key) | None, human message).

    Prefers mkcert (trusted once its CA is installed on the phone), else self-signed.
    Regenerates when the LAN IP changed or the cert is about to expire.
    """
    cert_file = os.path.join(cert_dir, "cert.pem")
    key_file = os.path.join(cert_dir, "key.pem")
    if _cert_is_usable(cert_file, key_file, ip):
        return (cert_file, key_file), "using existing certificate"
    try:
        os.makedirs(cert_dir, exist_ok=True)
    except OSError as e:
        return None, f"cannot create {cert_dir}: {e}"
    if _mkcert(cert_file, key_file, ip):
        return (cert_file, key_file), f"mkcert certificate generated for {ip}"
    try:
        _self_signed(cert_file, key_file, ip)
    except ImportError:
        return None, "'cryptography' is not installed (pip install cryptography) -> falling back to HTTP"
    except Exception as e:
        return None, f"certificate generation failed ({e}) -> falling back to HTTP"
    return (cert_file, key_file), f"self-signed certificate generated for {ip}"


# ------------------------------------------------------------------ zero-cert HTTPS (local-ip.sh)
LOCALIP_DOMAIN = "local-ip.sh"
LOCALIP_CERT_URL = "https://local-ip.sh/server.pem"
LOCALIP_KEY_URL = "https://local-ip.sh/server.key"
TLS_MODES = ("auto", "trusted", "http", "selfsigned", "custom")


def localip_hostname(ip: str) -> str:
    """192.168.1.42 -> 192-168-1-42.local-ip.sh (single label: the wildcard covers one level)."""
    return f"{ip.replace('.', '-')}.{LOCALIP_DOMAIN}"


def _http_get(url: str, timeout: float) -> bytes:
    import urllib.request

    req = urllib.request.Request(url, headers={"User-Agent": "open-web-controller"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed https URL
        return resp.read(256 * 1024)


def _check_wildcard_pair(cert_pem: bytes, key_pem: bytes, min_days: int = 0) -> bool:
    """True if cert covers *.local-ip.sh, is valid for > min_days, and matches the key."""
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization

        cert = x509.load_pem_x509_certificate(cert_pem)
        key = serialization.load_pem_private_key(key_pem, password=None)
        try:
            not_after = cert.not_valid_after_utc
        except AttributeError:  # cryptography < 42
            not_after = cert.not_valid_after.replace(tzinfo=dt.timezone.utc)
        if not_after - dt.datetime.now(dt.timezone.utc) <= dt.timedelta(days=min_days):
            return False
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        if f"*.{LOCALIP_DOMAIN}" not in san.get_values_for_type(x509.DNSName):
            return False
        pub = serialization.PublicFormat.SubjectPublicKeyInfo
        enc = serialization.Encoding.DER
        return cert.public_key().public_bytes(enc, pub) == key.public_key().public_bytes(enc, pub)
    except Exception:
        return False


def fetch_localip_cert(cache_dir: str, timeout: float = 5.0, fetch=_http_get,
                       force: bool = False) -> tuple[tuple[str, str] | None, str]:
    """Return cached/downloaded local-ip.sh (cert, key) paths, or (None, reason).

    Uses the cache when it has >15 days left (unless `force`); otherwise downloads (bounded by
    `timeout` seconds in total). If the download fails, falls back to a still-valid cache.
    server.pem is stored exactly as served: the leaf followed by its intermediate(s).
    """
    cert_file = os.path.join(cache_dir, "server.pem")
    key_file = os.path.join(cache_dir, "server.key")

    def read_cache() -> tuple[bytes, bytes] | None:
        try:
            with open(cert_file, "rb") as c, open(key_file, "rb") as k:
                return c.read(), k.read()
        except OSError:
            return None

    cached = read_cache()
    if cached and not force and _check_wildcard_pair(*cached, min_days=15):
        return (cert_file, key_file), "cached local-ip.sh certificate"

    deadline = time.monotonic() + timeout
    try:
        cert_pem = fetch(LOCALIP_CERT_URL, max(0.5, deadline - time.monotonic()))
        key_pem = fetch(LOCALIP_KEY_URL, max(0.5, deadline - time.monotonic()))
        if not _check_wildcard_pair(cert_pem, key_pem, min_days=0):
            raise ValueError("downloaded certificate is invalid or expired")
        _write_pair_atomically(cert_file, key_file, cert_pem, key_pem)
        return (cert_file, key_file), "downloaded local-ip.sh certificate"
    except Exception as e:
        # Re-validate what is actually on disk: a half-finished earlier refresh must never be
        # reported usable. If the disk pair is broken but our in-memory copy is good, restore it.
        on_disk = read_cache()
        if on_disk and _check_wildcard_pair(*on_disk, min_days=0) and _loads_in_ssl(cert_file, key_file):
            return (cert_file, key_file), f"using cached local-ip.sh certificate (refresh failed: {e})"
        if cached and _check_wildcard_pair(*cached, min_days=0):
            try:
                _write_pair_atomically(cert_file, key_file, *cached)
                return (cert_file, key_file), f"using cached local-ip.sh certificate (refresh failed: {e})"
            except Exception:
                pass
        return None, f"could not get the local-ip.sh certificate ({e})"


def verify_trusted_chain(cert_file: str, key_file: str, hostname: str, cafile: str | None = None) -> str | None:
    """None if a phone would trust this pair for `hostname`, else the reason.

    Runs a real TLS handshake in memory: a server context loaded with the pair against
    ssl.create_default_context() (system trust store, or `cafile`) with server_hostname set.
    This catches a leaf-only server.pem (missing intermediate), a wrong name or an untrusted root.
    """
    import ssl

    try:
        server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server.load_cert_chain(cert_file, key_file)
        client_ctx = ssl.create_default_context(cafile=cafile)
        s_in, s_out, c_in, c_out = (ssl.MemoryBIO() for _ in range(4))
        srv = server.wrap_bio(s_in, s_out, server_side=True)
        cli = client_ctx.wrap_bio(c_in, c_out, server_hostname=hostname)
        cli_done = srv_done = False
        for _ in range(20):
            if not cli_done:
                try:
                    cli.do_handshake()
                    cli_done = True
                except ssl.SSLWantReadError:
                    pass
            s_in.write(c_out.read())
            if not srv_done:
                try:
                    srv.do_handshake()
                    srv_done = True
                except ssl.SSLWantReadError:
                    pass
                except ssl.SSLError:
                    pass  # the client rejected us; its own error below says why
            c_in.write(s_out.read())
            if cli_done:
                return None
        return "TLS handshake did not complete"
    except ssl.SSLCertVerificationError as e:
        return e.verify_message or str(e)
    except (ssl.SSLError, OSError, ValueError) as e:
        return str(e)


def _ssl_load_error(cert_file: str, key_file: str) -> str | None:
    """None if the pair loads as a TLS server certificate, else a readable reason."""
    import ssl

    try:
        ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(cert_file, key_file)
        return None
    except ssl.SSLError as e:
        reason = getattr(e, "reason", None) or str(e)
        if "KEY_VALUES_MISMATCH" in str(reason).upper():
            return "the key does not belong to the certificate (swapped or mismatched --cert/--key?)"
        return f"not a valid PEM certificate/key pair ({reason})"
    except (OSError, ValueError) as e:
        return str(e)


def _loads_in_ssl(cert_file: str, key_file: str) -> bool:
    return _ssl_load_error(cert_file, key_file) is None


def _replace_with_retry(src: str, dst: str, attempts: int = 10, delay: float = 0.05) -> None:
    """os.replace, retried briefly on PermissionError.

    On Windows, antivirus or the search indexer often holds a just-written file open for a moment,
    so renaming it fails with "access denied" (WinError 5/32). Without a retry, trusted HTTPS
    would sometimes fall back to plain HTTP on a fresh download."""
    for i in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == attempts - 1:
                raise
            time.sleep(delay * (i + 1))


def _write_pair_atomically(cert_file: str, key_file: str, cert_pem: bytes, key_pem: bytes) -> None:
    """Write both files to temp names, prove they load as a matching pair, then swap both in.

    Two renames can't be one atomic step, so the key (which is what a mismatch breaks) goes last
    and readers always re-validate the pair (see fetch_localip_cert)."""
    os.makedirs(os.path.dirname(cert_file) or ".", exist_ok=True)
    tmp_cert, tmp_key = cert_file + ".tmp", key_file + ".tmp"
    try:
        for path, data in ((tmp_cert, cert_pem), (tmp_key, key_pem)):
            with open(path, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
        if not _loads_in_ssl(tmp_cert, tmp_key):
            raise ValueError("certificate and key do not load as a pair")
        _replace_with_retry(tmp_cert, cert_file)
        _replace_with_retry(tmp_key, key_file)
    finally:
        for path in (tmp_cert, tmp_key):
            try:
                os.remove(path)
            except OSError:
                pass


def resolves_to(hostname: str, ip: str, timeout: float = 3.0) -> bool:
    """True if system DNS resolves `hostname` to `ip` within `timeout` seconds."""
    result: list = []

    def lookup():
        try:
            result.extend(i[4][0] for i in socket.getaddrinfo(hostname, None, socket.AF_INET))
        except OSError:
            pass

    t = threading.Thread(target=lookup, daemon=True)
    t.start()
    t.join(timeout)
    return ip in result


@dataclass
class TlsPlan:
    mode: str  # 'trusted' | 'http' | 'selfsigned' | 'custom'
    ssl_context: tuple[str, str] | None
    host: str  # hostname/IP used in the join URL
    message: str
    warnings: list = field(default_factory=list)

    @property
    def https(self) -> bool:
        return self.ssl_context is not None

    def urls(self, ip: str, port: int) -> tuple[str, str | None]:
        """(join_url, fallback_url). With HTTPS the plain-HTTP fallback runs on port+1."""
        if self.https:
            return f"https://{self.host}:{port}", f"http://{ip}:{port + 1}"
        return f"http://{ip}:{port}", None


def plan_tls(mode: str, cert_dir: str, ip: str, cert: str | None = None, key: str | None = None,
             fetch=_http_get, resolver=resolves_to, timeout: float = 5.0, verify=None) -> TlsPlan:
    """Pick how to serve. `auto` = trusted local-ip.sh HTTPS if it works, else plain HTTP.

    `verify(cert, key, hostname) -> error | None` proves phones will trust the pair before the
    trusted mode is advertised (default: verify_trusted_chain, a real verified TLS handshake).
    A pair that fails is re-downloaded once; if it still fails we serve plain HTTP."""
    mode = (mode or "auto").lower()
    if mode == "http":
        return TlsPlan("http", None, ip, "plain HTTP")
    if mode == "custom":
        if not (cert and key and os.path.exists(cert) and os.path.exists(key)):
            return TlsPlan("http", None, ip, "plain HTTP",
                           [f"--tls custom needs readable --cert and --key files (got {cert!r}, {key!r})"])
        err = _ssl_load_error(cert, key)
        if err:
            return TlsPlan("http", None, ip, "plain HTTP",
                           [f"--tls custom: can't use {cert!r} / {key!r}: {err}"])
        host = os.environ.get("OWC_PUBLIC_HOST") or ip
        return TlsPlan("custom", (cert, key), host, f"custom certificate {os.path.basename(cert)}")
    if mode == "selfsigned":
        ctx, msg = ensure_certificate(cert_dir, ip)
        if ctx is None:
            return TlsPlan("http", None, ip, "plain HTTP", [msg])
        return TlsPlan("selfsigned", ctx, ip, msg)

    # auto / trusted
    if not _is_lan_ip(ip):
        return TlsPlan("http", None, ip, "plain HTTP", ["no LAN IPv4 address found; trusted HTTPS needs one"])
    started = time.monotonic()
    cache = os.path.join(cert_dir, LOCALIP_DOMAIN)
    ctx, msg = fetch_localip_cert(cache, timeout=timeout, fetch=fetch)
    if ctx is None:
        return TlsPlan("http", None, ip, "plain HTTP", [msg])
    host = localip_hostname(ip)
    verify = verify or verify_trusted_chain
    err = verify(*ctx, host)
    if err:  # e.g. a leaf-only cache: phones would show a certificate warning
        ctx, msg = fetch_localip_cert(cache, timeout=max(1.0, timeout - (time.monotonic() - started)),
                                      fetch=fetch, force=True)
        err2 = verify(*ctx, host) if ctx is not None else msg
        if err2:
            return TlsPlan("http", None, ip, "plain HTTP",
                           [f"the local-ip.sh certificate would not be trusted by phones ({err}); re-download: {err2}"])
        msg = f"{msg} (replaced an untrusted cached copy: {err})"
    remaining = max(1.0, timeout - (time.monotonic() - started))
    if not resolver(host, ip, remaining):
        return TlsPlan("http", None, ip, "plain HTTP", [
            f"{host} does not resolve to {ip} on this network (router DNS-rebinding protection or offline)",
        ])
    return TlsPlan("trusted", ctx, host, msg)
