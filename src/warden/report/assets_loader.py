"""Plantillas de los informes: HTML autocontenido, sin dependencias externas."""
from __future__ import annotations

import html
import json
from pathlib import Path

ASSETS = Path(__file__).parent / "assets"


def render(template: str, title: str, data: dict) -> str:
    # "<" escapado: ningún texto de la malla puede cerrar el <script> ni abrir un comentario HTML.
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str).replace("<", "\\u003c")
    read = lambda name: (ASSETS / name).read_text(encoding="utf-8")
    return (read(template).replace("__TITLE__", html.escape(title)).replace("__CSS__", read("base.css"))
            .replace("__JS__", read("base.js")).replace("__DATA__", payload))
