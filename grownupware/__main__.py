"""grownupware: a BabyWare replacement on top of PAI.

    grownupware --config ../pai/config/pai.conf
"""

import argparse
import logging

from paradox.config import config as cfg


def main():
    parser = argparse.ArgumentParser(description="Paradox MG6250 console on PAI")
    parser.add_argument(
        "--config", help="PAI configuration file (default: PAI's own search path)"
    )
    parser.add_argument("--host", default="127.0.0.1", help="listen address")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--show", action="store_true", help="open a browser")
    args = parser.parse_args()

    cfg.load(args.config)
    from .config_file import apply_overrides

    apply_overrides()  # only the panel connection: no MQTT, no IP interface

    from paradox.main import configure_logger

    configure_logger(logging.getLogger("PAI"))
    logging.getLogger("grownupware").setLevel(logging.INFO)
    logging.getLogger("grownupware").addHandler(logging.StreamHandler())

    from nicegui import ui

    from . import app  # noqa: F401  registers the page

    ui.run(
        host=args.host,
        port=args.port,
        title="Grownupware",
        reload=False,
        show=args.show,
        favicon="🛡️",
    )


if __name__ == "__main__":
    main()
