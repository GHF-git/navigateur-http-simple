

import base64
import gzip
import hashlib
import html
import os
import shutil
import socket
import ssl
import struct
import subprocess
import threading
import time
import zlib
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT, PORT_HTTPS = 8000, 8443
LOGIN = "Basic " + base64.b64encode(b"isims:isims2026").decode()
DEMARRAGE = formatdate(time.time(), usegmt=True)
COMPTEUR = [0]


def png(r, g, b):
    """Petite image PNG unie (80 x 40), sans bibliothèque."""
    lignes = (b"\x00" + bytes([r, g, b]) * 80) * 40
    def bloc(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + bloc(b"IHDR", struct.pack(">IIBBBBB", 80, 40, 8, 2, 0, 0, 0))
            + bloc(b"IDAT", zlib.compress(lignes)) + bloc(b"IEND", b""))


IMAGES = {"/img/rouge.png": png(220, 40, 40), "/img/vert.png": png(40, 160, 60), "/img/bleu.png": png(40, 80, 200)}


def echapper(texte):
    """Tout ce qui vient du client est échappé avant d'être mis dans la page (sinon : injection HTML / XSS)."""
    return html.escape(texte if isinstance(texte, str) else texte.decode("utf-8", "replace"))


def page(titre, contenu=""):
    return (f"<html><head><meta charset='utf-8'><title>{titre}</title></head><body>"
            f"<h1>{titre}</h1>{contenu}<p><a href='/'>Accueil</a></p></body></html>").encode()


# Toutes les pages, dans l'ordre de l'accueil : (chemin, description courte)
PAGES = [
    ("/page1.html", "page simple"),
    ("/page2.html", "page simple"),
    ("/images", "page avec 3 images"),
    ("/img/rouge.png", "une image seule (Content-Type: image/png)"),
    ("/texte", "texte brut (Content-Type: text/plain)"),
    ("/liens", "liens relatifs, ../, ?question et #ancre"),
    ("/accents", "page en UTF-8 : é, ç, €, arabe"),
    ("/redirection", "302 vers page1"),
    ("/ancienne-page", "301 vers page2"),
    ("/boucle", "redirection infinie"),
    ("/formulaire", "POST → 303 → /merci"),
    ("/creer", "POST → 201 Created"),
    ("/vide", "204 No Content"),
    ("/prive", "401 (isims / isims2026)"),
    ("/interdit", "403"),
    ("/erreur", "500"),
    ("/cookie", "dépose 3 cookies"),
    ("/cookie/voir", "cookies reçus"),
    ("/cookie/supprimer", "efface les cookies"),
    ("/cache", "gardée 20 jours en cache (max-age) + ETag"),
    ("/revalider", "no-cache → 304"),
    ("/no-store", "jamais en cache"),
    ("/chunked", "corps en morceaux"),
    ("/gzip", "corps compressé"),
    ("/fermer", "Connection: close"),
    ("/sans-longueur", "fin = fermeture"),
    ("/entetes", "en-têtes reçus (essayer HEAD)"),
    ("/nexiste-pas", "page inexistante → 404"),
]


class Serveur(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 15                       # connexion Keep-Alive inactive fermée après 15 s

    def repondre(self, code, corps=b"", en_tetes=(), type_="text/html; charset=utf-8"):
        # Cache pour TOUTES les pages 200 : ETag = empreinte du contenu + no-cache (= toujours revalider).
        # 2e visite → le navigateur envoie If-None-Match → si le contenu n'a pas changé → 304.
        # (sauf les pages qui gèrent déjà leur cache, ou qui déposent des cookies)
        noms = {k.lower() for k, _ in en_tetes}
        if code == 200 and self.command in ("GET", "HEAD") and not noms & {"cache-control", "etag", "set-cookie"}:
            etag = '"' + hashlib.md5(corps).hexdigest()[:12] + '"'
            en_tetes = list(en_tetes) + [("ETag", etag), ("Cache-Control", "no-cache")]
            if self.headers.get("If-None-Match") == etag:
                code = 304
        self.send_response(code)
        if code not in (204, 304):
            self.send_header("Content-Type", type_)
            self.send_header("Content-Length", str(len(corps)))
        for k, v in en_tetes:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD" and code not in (204, 304):
            self.wfile.write(corps)

    def do_GET(self):
        self.traiter()

    def do_HEAD(self):
        self.traiter()

    def do_POST(self):
        self.traiter()

    def traiter(self):
        if not self.headers.get("Host"):
            return self.repondre(400, page("400 Bad Request", "<p>En-tête Host manquant.</p>"))
        chemin = self.path.split("?")[0]
        corps_requete = self.rfile.read(int(self.headers.get("Content-Length") or 0))

        if chemin == "/":
            liste = "".join(f"<li><a href='{c}'>{c}</a> — {d}</li>" for c, d in PAGES)
            return self.repondre(200, page("Pages du serveur", f"<ul>{liste}</ul>"))
        if chemin in ("/page1.html", "/page2.html"):
            return self.repondre(200, page({"/page1.html": "Page 1", "/page2.html": "Page 2"}[chemin]))
        if chemin == "/images":
            imgs = "".join(f"<img src='{c}'> " for c in IMAGES)
            return self.repondre(200, page("Images", f"<p>{imgs}</p>"))
        if chemin in IMAGES:
            return self.repondre(200, IMAGES[chemin], [("Cache-Control", "max-age=60")], "image/png")
        if chemin == "/redirection":
            return self.repondre(302, b"", [("Location", "/page1.html")])
        if chemin == "/ancienne-page":
            return self.repondre(301, b"", [("Location", "/page2.html")])
        if chemin == "/boucle":
            return self.repondre(302, b"", [("Location", "/boucle")])
        if chemin == "/formulaire":
            if self.command == "POST":
                return self.repondre(303, b"", [("Location", "/merci")])
            return self.repondre(200, page("Formulaire", "<p>Choisissez <b>POST</b>, écrivez un corps "
                                                         "(ex. nom=olive), puis Aller.</p>"))
        if chemin == "/merci":
            return self.repondre(200, page("Merci"))
        if chemin == "/creer":
            if self.command != "POST":
                return self.repondre(200, page("Créer", "<p>Choisissez <b>POST</b>, écrivez un corps "
                                                    "(ex. nom=olive), puis Aller → 201 Created.</p>"))
            COMPTEUR[0] += 1
            return self.repondre(201, page("Créé", f"<p>Reçu : {echapper(corps_requete)}</p>"),
                                 [("Location", f"/objet/{COMPTEUR[0]}")])
        if chemin == "/vide":
            return self.repondre(204)
        if chemin.startswith("/prive"):
            if self.headers.get("Authorization") != LOGIN:
                return self.repondre(401, page("401 Non autorisé"), [("WWW-Authenticate", 'Basic realm="prive"')])
            return self.repondre(200, page("Zone privée"))
        if chemin == "/interdit":
            return self.repondre(403, page("403 Interdit"))
        if chemin == "/erreur":
            return self.repondre(500, page("500 Erreur du serveur"))
        if chemin == "/cookie":
            return self.repondre(200, page("Cookies déposés"), [
                ("Set-Cookie", "session=abc123; Path=/; HttpOnly"),
                ("Set-Cookie", "langue=fr; Path=/"),
                ("Set-Cookie", "jeton=XYZ; Path=/; Secure")])
        if chemin == "/cookie/voir":
            return self.repondre(200, page("Cookies reçus", f"<p>{echapper(self.headers.get('Cookie') or '(aucun)')}</p>"))
        if chemin == "/cookie/supprimer":
            return self.repondre(200, page("Cookies supprimés"), [
                ("Set-Cookie", "session=; Path=/; Max-Age=0"), ("Set-Cookie", "langue=; Path=/; Max-Age=0")])
        if chemin == "/cache":
            etag = '"v1"'                                  # même version tant que le serveur tourne
            vingt_jours = f"max-age={20 * 24 * 3600}"      # 20 jours = 1 728 000 secondes
            if self.headers.get("If-None-Match") == etag:
                return self.repondre(304, en_tetes=[("ETag", etag), ("Cache-Control", vingt_jours)])
            return self.repondre(200, page("Cache", f"<p>Générée à {time.strftime('%H:%M:%S')}</p>"),
                                 [("ETag", etag), ("Cache-Control", vingt_jours)])
        if chemin == "/revalider":
            if self.headers.get("If-Modified-Since") == DEMARRAGE:
                return self.repondre(304, en_tetes=[("Last-Modified", DEMARRAGE), ("Cache-Control", "no-cache")])
            return self.repondre(200, page("Revalider"), [("Last-Modified", DEMARRAGE), ("Cache-Control", "no-cache")])
        if chemin == "/no-store":
            return self.repondre(200, page("No-store"), [("Cache-Control", "no-store")])
        if chemin == "/chunked":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            if self.command == "HEAD":                      # HEAD : jamais de corps
                return
            contenu = page("Chunked", "<p>" + "morceau " * 40 + "</p>")
            for i in range(0, len(contenu), 100):           # morceaux de 100 octets
                morceau = contenu[i:i + 100]
                self.wfile.write(f"{len(morceau):x}\r\n".encode() + morceau + b"\r\n")
            self.wfile.write(b"0\r\n\r\n")
            return
        if chemin == "/gzip":
            contenu = page("Gzip", "<p>" + "texte répété " * 100 + "</p>")
            if "gzip" in (self.headers.get("Accept-Encoding") or ""):
                return self.repondre(200, gzip.compress(contenu), [("Content-Encoding", "gzip")])
            return self.repondre(200, contenu)
        if chemin == "/fermer":
            self.close_connection = True
            return self.repondre(200, page("Fermer"), [("Connection", "close")])
        if chemin == "/sans-longueur":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(page("Sans longueur"))
            self.close_connection = True
            return
        if chemin == "/entetes":
            lignes = "".join(f"<li>{echapper(k)}: {echapper(v)}</li>" for k, v in self.headers.items())
            return self.repondre(200, page("En-têtes reçus", f"<ul>{lignes}</ul>"))
        if chemin.startswith("/objet/"):
            return self.repondre(200, page("Objet " + echapper(chemin[7:])))
        if chemin == "/texte":
            return self.repondre(200, "Bonjour !\nCeci est du texte brut, pas du HTML : <b> reste <b>.\n".encode(),
                                 type_="text/plain; charset=utf-8")
        if chemin == "/liens":
            return self.repondre(200, page("Liens", "<p><a href='#bas'>aller en bas (#ancre, sans requête)</a></p>"
                                           "<p><a href='page1.html'>page1.html (relatif)</a></p>"
                                           "<p><a href='dossier/sous-page'>dossier/sous-page</a></p>"
                                           "<p><a href='?q=olive'>?q=olive (même page + question)</a></p>"
                                           "<p><a href='/accents'>/accents (é, ç, à en UTF-8)</a></p>"
                                           + "<p>.</p>" * 40 + "<p><a name='bas'></a><b>Bas de la page</b></p>"))
        if chemin == "/dossier/sous-page":
            return self.repondre(200, page("Sous-page", "<p><a href='../page2.html'>../page2.html "
                                                        "(remonter d'un dossier)</a></p>"))
        if chemin == "/accents":
            return self.repondre(200, page("Accents", "<p>Café, garçon, à bientôt — 100 € — مرحبا</p>"))
        return self.repondre(404, page("404 Page introuvable", f"<p>{echapper(chemin)}</p>"))


class ServeurIPv6(ThreadingHTTPServer):
    address_family = socket.AF_INET6


def demarrer(port, contexte=None):
    """Écoute sur 127.0.0.1 (IPv4) ET ::1 (IPv6) : « localhost » marche dans les deux cas. Jamais sur le réseau."""
    for classe, adresse in ((ThreadingHTTPServer, "127.0.0.1"), (ServeurIPv6, "::1")):
        try:
            srv = classe((adresse, port), Serveur)
        except OSError:
            continue                                         # pas d'IPv6 sur la machine : tant pis
        if contexte:                                         # le TLS se négocie dans le fil du client
            srv.socket = contexte.wrap_socket(srv.socket, server_side=True, do_handshake_on_connect=False)
        threading.Thread(target=srv.serve_forever, daemon=True).start()


if __name__ == "__main__":
    demarrer(PORT)
    print(f"http://localhost:{PORT}/")
    dossier = os.path.join(os.path.dirname(os.path.abspath(__file__)), "certs")
    cert, cle = os.path.join(dossier, "cert.pem"), os.path.join(dossier, "cle.pem")
    if shutil.which("openssl") and not os.path.exists(cert):
        os.makedirs(dossier, exist_ok=True)
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "365", "-keyout", cle,
                        "-out", cert, "-subj", "/CN=localhost"], capture_output=True)
    if os.path.exists(cert):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, cle)
        demarrer(PORT_HTTPS, ctx)
        print(f"https://localhost:{PORT_HTTPS}/  (certificat auto-signé)")
    print("Ctrl+C pour arrêter")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
