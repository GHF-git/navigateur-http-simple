"""Petit serveur de test : sert le dossier site/ sur http://localhost:8000/

Lancer (dans un autre terminal) :  python3 serveur_test.py
"""

import functools
import os
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer


class Gestionnaire(SimpleHTTPRequestHandler):
    protocol_version = "HTTP/1.1"          # répondre en HTTP/1.1 (et pas 1.0)

    def send_head(self):
        if self.path == "/ancienne-page":  # une redirection pour la démonstration
            self.send_response(301)
            self.send_header("Location", "/page2.html")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return None
        return super().send_head()


dossier = os.path.join(os.path.dirname(os.path.abspath(__file__)), "site")
serveur = ThreadingHTTPServer(("127.0.0.1", 8000), functools.partial(Gestionnaire, directory=dossier))
print("Serveur de test : http://localhost:8000/   (Ctrl+C pour arrêter)")
serveur.serve_forever()
