"""Пароли, токены, шифрование секретов подключений, защита от SSRF."""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import secrets
import socket
import time
from collections import defaultdict, deque
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken


# --- пароли ---------------------------------------------------------------
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def verify_password(password: str, stored: str | None) -> bool:
    try:
        _, salt, digest = (stored or "").split("$")
        actual = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=2 ** 14, r=8, p=1, dklen=32)
        return hmac.compare_digest(actual, base64.b64decode(digest))
    except (ValueError, TypeError):
        return False


# --- токены ---------------------------------------------------------------
def new_token(prefix: str = "") -> str:
    return prefix + secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# --- шифрование секретов --------------------------------------------------
class SecretBox:
    """Заголовки авторизации чужих RAG хранятся только в зашифрованном виде."""

    def __init__(self, key: str):
        self._fernet = Fernet(base64.urlsafe_b64encode(hashlib.sha256(key.encode()).digest()))

    def seal(self, text: str) -> str:
        return self._fernet.encrypt(text.encode()).decode()

    def open(self, blob: str) -> str:
        try:
            return self._fernet.decrypt(blob.encode()).decode()
        except InvalidToken as ex:
            raise ValueError("секрет не расшифровывается: изменился SECRET_KEY") from ex


# --- SSRF -----------------------------------------------------------------
class UnsafeURL(ValueError):
    pass


def check_url(url: str, allow_private: bool) -> str | None:
    """Сервис ходит по адресу, который ввёл пользователь, — проверяем, куда именно.

    Возвращает IP, к которому нужно подключаться, либо None, если ограничений нет.
    Подключение идёт к уже проверенному адресу, а не к имени: иначе DNS мог бы между
    проверкой и запросом вернуть внутренний адрес (DNS rebinding).
    """
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise UnsafeURL("нужен адрес вида https://host/path")
    if allow_private:
        return None
    try:
        infos = socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80),
                                   type=socket.SOCK_STREAM)
    except socket.gaierror as ex:
        raise UnsafeURL(f"не удалось разрешить имя {parsed.hostname}") from ex
    addresses = []
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        mapped = getattr(ip, "ipv4_mapped", None)  # ::ffff:10.0.0.1 — тот же внутренний адрес
        if mapped is not None:
            ip = mapped
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                or ip.is_multicast or ip.is_unspecified):
            raise UnsafeURL("адрес ведёт во внутреннюю сеть — такие подключения запрещены. "
                            "В self-hosted установке их можно разрешить флагом ALLOW_PRIVATE_TARGETS=true")
        addresses.append(ip)
    if not addresses:
        raise UnsafeURL(f"не удалось разрешить имя {parsed.hostname}")
    v4 = [ip for ip in addresses if ip.version == 4]
    return str((v4 or addresses)[0])


def pin(url: str, ip: str) -> tuple[str, str]:
    """(адрес с IP вместо имени, значение заголовка Host)."""
    parsed = urlparse(url)
    literal = f"[{ip}]" if ":" in ip else ip
    port = f":{parsed.port}" if parsed.port else ""
    return parsed._replace(netloc=literal + port).geturl(), (parsed.hostname or "") + port


# --- ограничение частоты --------------------------------------------------
class SharedRateLimiter:
    """Скользящее окно в базе: один счётчик на все процессы и экземпляры сервиса.

    Для редких чувствительных действий (вход, регистрация, письма, проверка подключения): запись в базу на каждое
    из них допустима. Общий лимит запросов к API остаётся в памяти процесса — там запросов на порядки больше.
    Проверка и запись не атомарны: при одновременных попытках лимит может быть превышен на единицы.
    """

    def __init__(self, db):
        self.db = db

    def allow(self, key: str, limit: int, window: float) -> bool:
        now = time.time()
        used = self.db.one("SELECT COUNT(*) c FROM rate_events WHERE key=? AND at>?", key, now - window)["c"]
        if used >= limit:
            return False
        self.db.x("INSERT INTO rate_events (key, at) VALUES (?, ?)", key, now)
        return True


class RateLimiter:
    """Скользящее окно в памяти процесса: для частых проверок, где запись в базу была бы дорогой."""

    def __init__(self):
        self._hits: dict[str, deque] = defaultdict(deque)

    def allow(self, key: str, limit: int, window: float) -> bool:
        now = time.monotonic()
        q = self._hits[key]
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        return True
