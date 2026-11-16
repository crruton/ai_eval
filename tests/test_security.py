import socket

import pytest

from app.connectors import HttpConnector, normalize_http_config
from app.security import SecretBox, UnsafeURL, check_url, hash_password, pin, verify_password


def fake_dns(monkeypatch, *ips):
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, **kw: [
        (socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in ips])


def test_passwords_and_secret_box():
    stored = hash_password("correct horse")
    assert verify_password("correct horse", stored) and not verify_password("wrong", stored)
    assert not verify_password("x", None) and not verify_password("x", "garbage")
    box = SecretBox("k1")
    assert box.open(box.seal("Bearer abc")) == "Bearer abc"
    with pytest.raises(ValueError):
        SecretBox("k2").open(box.seal("Bearer abc"))


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.5", "192.168.1.1", "169.254.169.254", "::1", "fd00::1",
                                "::ffff:10.0.0.1", "0.0.0.0"])
def test_internal_addresses_rejected(monkeypatch, ip):
    fake_dns(monkeypatch, ip)
    with pytest.raises(UnsafeURL):
        check_url("https://rag.example.com/ask", allow_private=False)
    assert check_url("https://rag.example.com/ask", allow_private=True) is None


def test_one_internal_record_poisons_the_whole_name(monkeypatch):
    fake_dns(monkeypatch, "93.184.216.34", "10.0.0.5")
    with pytest.raises(UnsafeURL):
        check_url("https://rag.example.com/ask", allow_private=False)


def test_request_goes_to_the_checked_ip_not_to_the_name(monkeypatch):
    """Защита от DNS rebinding: после проверки имя больше не разрешается."""
    fake_dns(monkeypatch, "2606:2800:220:1::1", "93.184.216.34")
    assert check_url("https://rag.example.com:8443/ask", False) == "93.184.216.34"
    assert pin("https://rag.example.com:8443/ask?x=1", "93.184.216.34") == ("https://93.184.216.34:8443/ask?x=1", "rag.example.com:8443")
    assert pin("http://rag.example.com/ask", "2606:2800:220:1::1") == ("http://[2606:2800:220:1::1]/ask", "rag.example.com")
    box = SecretBox("k")
    cfg = normalize_http_config({"url": "https://rag.example.com:8443/ask", "headers": {"Authorization": "Bearer s"}}, box)
    conn = HttpConnector(cfg, box, allow_private=False, max_bytes=1000)
    req = conn.build_request({"id": "c1", "question": "Вопрос?"})
    assert req.url.host == "93.184.216.34" and req.url.port == 8443
    assert req.headers["host"] == "rag.example.com:8443" and req.headers["authorization"] == "Bearer s"
    assert req.extensions["sni_hostname"] == "rag.example.com"
    assert "Вопрос?" in req.content.decode()
    conn.close()


def test_pinned_ip_still_verifies_tls_for_the_original_name(monkeypatch, tmp_path):
    """Живой TLS-сервер с сертификатом на имя rag.test: подключаемся по IP, сертификат проверяется по имени."""
    import datetime
    import http.server
    import json
    import ssl
    import threading

    import httpx
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    import app.connectors as connectors

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "rag.test")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("rag.test")]), critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    (tmp_path / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (tmp_path / "key.pem").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                         serialization.NoEncryption()))
    seen = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            seen["host"] = self.headers["Host"]
            self.rfile.read(int(self.headers["Content-Length"]))
            body = json.dumps({"answer": "ok"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(tmp_path / "cert.pem", tmp_path / "key.pem")
    ctx.sni_callback = lambda sock, sni, _: seen.__setitem__("sni", sni)
    server.socket = ctx.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        port = server.server_port
        monkeypatch.setattr(connectors, "check_url", lambda url, allow_private: "127.0.0.1")
        box = SecretBox("k")
        trusted = ssl.create_default_context(cafile=str(tmp_path / "cert.pem"))

        def ask(host):
            conn = HttpConnector(normalize_http_config({"url": f"https://{host}:{port}/ask"}, box), box, False, 10_000)
            conn.client = httpx.Client(verify=trusted, timeout=5, trust_env=False)
            try:
                return conn.ask({"id": "c", "question": "q"})
            finally:
                conn.close()

        good = ask("rag.test")
        assert good["error"] is None and good["answer"] == "ok", good
        assert seen == {"sni": "rag.test", "host": f"rag.test:{port}"}
        assert ask("other.test")["error"]  # сертификат выдан на другое имя — соединение отклоняется
    finally:
        server.shutdown()
