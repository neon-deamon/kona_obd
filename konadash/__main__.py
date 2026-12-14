"""Start: python -m konadash [--sim | --port COM3] [--http-port 8765]"""
from __future__ import annotations

import argparse
import logging
import os
import threading
import webbrowser

from .collector import Collector, LogBuffer
from .server import serve


def main() -> None:
    ap = argparse.ArgumentParser(description="Kona EV Dashboard")
    ap.add_argument("--sim", action="store_true", help="direkt im Simulationsmodus starten")
    ap.add_argument("--sim-speed", type=float, default=10.0, help="Zeitraffer im Simulator (Standard 10)")
    ap.add_argument("--port", help="COM-Port des OBD-Adapters, z. B. COM3 oder /dev/ttyUSB0")
    ap.add_argument("--baud", type=int, help="Baudrate (Standard: automatisch)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--http-port", type=int, default=8765)
    ap.add_argument("--data", default=os.path.join(os.getcwd(), "data"), help="Ordner für die Datenbank")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--debug", action="store_true")
    args = ap.parse_args()

    buf = LogBuffer()
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger().addHandler(buf)

    col = Collector(args.data, buf)
    if args.sim:
        col.connect("sim", sim_factor=args.sim_speed)
    elif args.port:
        try:
            col.connect("elm", args.port, args.baud)
        except Exception as e:  # noqa: BLE001
            logging.error("Verbindung zu %s fehlgeschlagen: %s", args.port, e)

    httpd = serve(col, args.host, args.http_port)
    url = f"http://{args.host}:{args.http_port}/"
    print(f"\n  Kona EV Dashboard läuft: {url}\n  Beenden mit Strg+C\n")
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        col.disconnect()
        httpd.server_close()


if __name__ == "__main__":
    main()
