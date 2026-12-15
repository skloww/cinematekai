"""Dateiantworten, die einen Range-Kopf nicht selbst auswerten.

Eigenes Modul, weil beide es brauchen: der Trailer-Endpunkt (main.py) und
die Dateien der Oberflaeche (server.py) - und server.py importiert main,
nicht umgekehrt.
"""
from starlette.responses import FileResponse


class GanzeDatei(FileResponse):
    """FileResponse, die einen Range-Kopf der Anfrage NICHT selbst auswertet.

    Starlette 1.x beantwortet Bereichsanfragen in FileResponse selbst. Der
    Trailer-Endpunkt reicht ihr aber gerade die Anfragen weiter, deren
    Range-Kopf _trailer_bereich bewusst ignoriert (fremde Einheit, kaputte
    oder mehrere Bereiche) - die sollen die ganze Datei mit 200 bekommen, wie
    bis Starlette 0.38.6, statt einer 400 oder einer multipart-Antwort.
    Dasselbe gilt fuer die Dateien der Oberflaeche (server._datei_antwort):
    die brauchen keine Bereiche, also bekommen sie immer die ganze Datei."""

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http":
            scope = {**scope, "headers": [(k, v) for k, v in (scope.get("headers") or [])
                                          if k.lower() not in (b"range", b"if-range")]}
        await super().__call__(scope, receive, send)
