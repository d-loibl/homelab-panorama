"""`python -m app` - startet Uvicorn mit PANORAMA_HOST/PANORAMA_PORT aus der Umgebung.

So nutzt das Container-Image dieselben Einstellungen wie ein lokaler Start, statt
Host und Port im Dockerfile fest zu verdrahten.
"""

from __future__ import annotations

import uvicorn

from app.config import get_settings


def main() -> None:
    settings = get_settings()
    uvicorn.run(
        "app.main:app",
        host=settings.panorama_host,
        port=settings.panorama_port,
        access_log=False,
    )


if __name__ == "__main__":
    main()
