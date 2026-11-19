"""Только локальный HTTPS-прокси для E2E репетиции Codespaces; не публикует порт."""
import argparse
import http.client
import ipaddress
import re
import ssl
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--port', type=int, default=30443)
parser.add_argument('--gateway-port', type=int, default=3000)
parser.add_argument('--origin', required=True)
args = parser.parse_args()
if not re.fullmatch(r'https://ppr-test-[a-z0-9-]+-3000\.app\.github\.dev', args.origin):
    raise SystemExit('Разрешён только явно тестовый origin.')
folder = Path(__file__).resolve().parents[1] / '.local' / 'codespaces' / 'tls-test'
folder.mkdir(parents=True, exist_ok=True, mode=0o700)
key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'PPR local test only')])
now = datetime.now(timezone.utc)
certificate = x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(
    x509.random_serial_number()).not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(days=1)).add_extension(
    x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]), critical=False).sign(key, hashes.SHA256())
key_file, cert_file = folder / 'key.pem', folder / 'cert.pem'
key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
key_file.chmod(0o600)
cert_file.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
local_origin = f'https://127.0.0.1:{args.port}'


class Proxy(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def handle_request(self):
        size = int(self.headers.get('Content-Length', 0))
        if size > 32_000_000:
            self.send_error(413)
            return
        headers = {key: value for key, value in self.headers.items() if key.lower() not in ('host', 'connection', 'transfer-encoding')}
        headers['Host'] = args.origin.removeprefix('https://')
        if headers.get('Origin') == local_origin:
            headers['Origin'] = args.origin
        connection = http.client.HTTPConnection('127.0.0.1', args.gateway_port, timeout=40)
        try:
            connection.request(self.command, self.path, self.rfile.read(size) if size else None, headers)
            result = connection.getresponse()
            data = result.read()
            self.send_response(result.status)
            for key, value in result.getheaders():
                if key.lower() not in ('connection', 'transfer-encoding', 'content-length'):
                    self.send_header(key, value)
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        finally:
            connection.close()

    do_GET = do_POST = do_PATCH = do_DELETE = do_HEAD = handle_request


server = ThreadingHTTPServer(('127.0.0.1', args.port), Proxy)
context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain(cert_file, key_file)
server.socket = context.wrap_socket(server.socket, server_side=True)
print(f'Локальная имитация HTTPS Codespaces: {local_origin}', flush=True)
try:
    server.serve_forever()
finally:
    server.server_close()
