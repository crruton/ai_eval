"""Запуск AI Eval как настольного приложения: `aieval.exe`, `python -m app`.

Поднимает сервер на этом компьютере и открывает интерфейс в браузере.
Данные лежат в каталоге пользователя, поэтому переживают обновление exe.
"""
from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

APP = "AIEval"


def user_data_dir() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    return Path(base) / APP


def free_port(host: str, wanted: int) -> int:
    """Занятый порт — не повод падать: берём следующий свободный."""
    for port in range(wanted, wanted + 50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, port))
                return port
            except OSError:
                continue
    raise SystemExit(f"No free port in {wanted}..{wanted + 49}")


def open_when_ready(url: str) -> None:
    for _ in range(100):
        try:
            urllib.request.urlopen(url + "/healthz", timeout=1)
            webbrowser.open(url)
            return
        except OSError:
            time.sleep(0.2)


def main(argv: list[str] | None = None) -> None:
    for stream in (sys.stdout, sys.stderr):  # консоль Windows не всегда в UTF-8
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    frozen = getattr(sys, "frozen", False)
    parser = argparse.ArgumentParser(prog="aieval", description="AI Eval - graph-based RAG testing (local app)")
    parser.add_argument("--host", default="127.0.0.1", help="interface to listen on (default: 127.0.0.1, this computer only)")
    parser.add_argument("--port", type=int, default=8080, help="preferred port (default: 8080; the next free one is used if busy)")
    parser.add_argument("--data-dir", help="where to keep the database (default: per-user application data)")
    parser.add_argument("--no-browser", action="store_true", help="do not open the browser")
    args = parser.parse_args(argv)

    if args.data_dir:
        os.environ["DATA_DIR"] = args.data_dir
    elif frozen:
        os.environ.setdefault("DATA_DIR", str(user_data_dir()))
    # Локальное приложение тестирует RAG на этом же компьютере или в своей сети —
    # запрет внутренних адресов здесь только мешал бы. Публичный сервер запускают иначе (uvicorn / Docker).
    if args.host in ("127.0.0.1", "localhost", "::1"):
        os.environ.setdefault("ALLOW_PRIVATE_TARGETS", "true")

    import uvicorn

    from .api import create_app
    from .config import Settings

    cfg = Settings()
    port = free_port(args.host, args.port)
    url = f"http://{'localhost' if args.host in ('127.0.0.1', '0.0.0.0') else args.host}:{port}"
    print(f"\n  AI Eval is running: {url}\n  Data directory:     {cfg.data_dir}\n  Press Ctrl+C to stop.\n", flush=True)
    if not args.no_browser:
        threading.Thread(target=open_when_ready, args=(url,), daemon=True).start()
    uvicorn.run(create_app(cfg), host=args.host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
