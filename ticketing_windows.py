#!/usr/bin/env python3
"""Windows executable entrypoint for the ticketing prototype."""

from __future__ import annotations

import threading
import time
import webbrowser

import ticketing


DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080


def main() -> None:
    ticketing.init_db(ticketing.DB_PATH)
    url = f"http://{DEFAULT_HOST}:{DEFAULT_PORT}/tickets"

    t = threading.Thread(
        target=ticketing.run_server,
        kwargs={"host": DEFAULT_HOST, "port": DEFAULT_PORT, "db_path": ticketing.DB_PATH},
        daemon=True,
    )
    t.start()

    time.sleep(0.8)
    webbrowser.open(url)

    print("장비 이상 티켓 시스템 서버가 실행되었습니다.")
    print(f"브라우저 접속 주소: {url}")
    print("종료하려면 Ctrl+C 를 누르세요.")

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("종료합니다.")


if __name__ == "__main__":
    main()
