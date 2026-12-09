"""Serveur de démonstration pour le navigateur HTTP/1.1.

Il expose une route par situation à montrer pendant la soutenance :
200, 201, 204, 206, 301, 302, 303, 304, 400 (Host manquant), 401, 403, 404, 500,
chunked, gzip, cookies, cache, Connection: close, boucle de redirections, proxy 407, HTTPS.

Ce n'est PAS le projet « serveur » (qui sera écrit à la main plus tard) :
ici on utilise http.server de la bibliothèque standard pour aller vite.

Lancement :  python serveur_demo/serveur_demo.py
  HTTP  : http://localhost:8080/
  HTTPS : https://localhost:8443/   (certificat auto-signé, si openssl est installé)
  Proxy : localhost:8081            (login proxy : proxy / proxy2026)
"""

import argparse
import base64
import gzip
import hashlib
import html
import json
import os
import shutil
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOGIN, MOT_DE_PASSE = "isims", "isims2026"
PROXY_LOGIN, PROXY_MDP = "proxy", "proxy2026"
KEEPALIVE_TIMEOUT = 15
DEMARRAGE = time.time()
COMPTEUR = {"n": 0}


def png(largeur=120, hauteur=40, couleur=(46, 125, 50)) -> bytes:
    """Génère une petite image PNG sans bibliothèque (pour tester les sous-ressources)."""
    lignes = b""
    for y in range(hauteur):
        lignes += b"\x00"
        for x in range(largeur):
            c = couleur if (x // 10 + y // 10) % 2 == 0 else (255, 255, 255)
            lignes += bytes(c)

    def bloc(type_, data):
        return struct.pack(">I", len(data)) + type_ + data + struct.pack(">I", zlib.crc32(type_ + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + bloc(b"IHDR", struct.pack(">IIBBBBB", largeur, hauteur, 8, 2, 0, 0, 0))
            + bloc(b"IDAT", zlib.compress(lignes)) + bloc(b"IEND", b""))


IMG_VERTE = png()
IMG_BLEUE = png(couleur=(21, 101, 192))
IMG_ORANGE = png(couleur=(230, 81, 0))
FICHIER_LONG = ("".join(f"Ligne {i:04d} : texte de démonstration pour les requêtes partielles (Range).\n"
                        for i in range(1, 201))).encode()
CSS = b"body { font-family: sans-serif; } h1 { color: #1b5e20; } code { background: #eee; }"


def page(titre: str, contenu: str) -> bytes:
    return f"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8"><title>{html.escape(titre)}</title>
<link rel="stylesheet" href="/static/style.css"></head>
<body><h1>{html.escape(titre)}</h1>{contenu}
<hr><p><a href="/">← Accueil du serveur de démo</a></p></body></html>""".encode()


ACCUEIL = page("Serveur de démonstration HTTP/1.1", """
<p><img src="/static/vert.png" alt="logo"> <img src="/static/bleu.png"> <img src="/static/orange.png"></p>
<p>Cette page contient 3 images et 1 CSS : regardez dans l'inspecteur qu'elles passent par la
<b>même connexion TCP</b> (Keep-Alive).</p>
<h2>Codes de statut</h2>
<ul>
<li><a href="/redirection">/redirection</a> — 302 vers /cible</li>
<li><a href="/permanent">/permanent</a> — 301 vers /cible</li>
<li><a href="/chaine">/chaine</a> — 3 redirections enchaînées</li>
<li><a href="/boucle">/boucle</a> — boucle infinie de redirections</li>
<li><a href="/creer">/creer</a> — faire un <b>POST</b> → 201 Created + Location</li>
<li><a href="/formulaire">/formulaire</a> — POST puis 303 See Other</li>
<li><a href="/vide">/vide</a> — 204 No Content</li>
<li><a href="/fichier.txt">/fichier.txt</a> — essayer l'en-tête <code>Range: bytes=0-99</code> → 206</li>
<li><a href="/prive/">/prive/</a> — 401, authentification Basic (isims / isims2026)</li>
<li><a href="/interdit">/interdit</a> — 403 Forbidden</li>
<li><a href="/nexiste-pas">/nexiste-pas</a> — 404 Not Found</li>
<li><a href="/erreur">/erreur</a> — 500 Internal Server Error</li>
<li><a href="/methode">/methode</a> — 405 si autre chose que GET</li>
</ul>
<h2>Mécanismes HTTP/1.1</h2>
<ul>
<li><a href="/cache">/cache</a> — Cache-Control: max-age=30 + ETag (rechargez : cache frais, puis 304)</li>
<li><a href="/revalider">/revalider</a> — no-cache + Last-Modified (rechargez : toujours 304)</li>
<li><a href="/expires">/expires</a> — Expires dans 45 jours (exercice du cours)</li>
<li><a href="/no-store">/no-store</a> — interdit au cache</li>
<li><a href="/chunked">/chunked</a> — Transfer-Encoding: chunked</li>
<li><a href="/gzip">/gzip</a> — Content-Encoding: gzip</li>
<li><a href="/cookie">/cookie</a> — Set-Cookie (session, Secure, HttpOnly)</li>
<li><a href="/cookie/voir">/cookie/voir</a> — ce que le navigateur renvoie</li>
<li><a href="/cookie/supprimer">/cookie/supprimer</a> — effacer les cookies</li>
<li><a href="/fermer">/fermer</a> — réponse avec Connection: close</li>
<li><a href="/sans-longueur">/sans-longueur</a> — corps délimité par la fermeture</li>
<li><a href="/entetes">/entetes</a> — renvoie les en-têtes reçus par le serveur</li>
</ul>
<p>Hôte virtuel : essayez <a href="http://site2.local:8080/">http://site2.local:8080/</a>
(même IP, autre en-tête Host → autre site).</p>
""")


class Gestionnaire(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"          # connexions persistantes
    server_version = "ServeurDemoISIMS/1.0"
    sys_version = ""
    timeout = KEEPALIVE_TIMEOUT             # ferme les connexions inactives (Keep-Alive)
    disable_nagle_algorithm = True          # TCP_NODELAY : pas d'attente de 40 ms entre en-têtes et corps
    mode_proxy = False

    # ------------------------------------------------------------- outils
    def log_message(self, fmt, *args):
        sys.stderr.write(f"[{'PROXY' if self.mode_proxy else 'WEB'}] {self.client_address[0]}:"
                         f"{self.client_address[1]} \"{self.requestline}\" {fmt % args if args else ''}\n")

    def envoyer(self, code, corps=b"", type_="text/html; charset=utf-8", en_tetes=None, raison=None):
        self.send_response(code, raison)
        if corps is not None and code not in (204, 304):
            self.send_header("Content-Type", type_)
        for k, v in (en_tetes or []):
            self.send_header(k, v)
        if code not in (204, 304) and not any(k.lower() == "transfer-encoding" for k, _ in (en_tetes or [])):
            self.send_header("Content-Length", str(len(corps)))
        self.send_header("Keep-Alive", f"timeout={KEEPALIVE_TIMEOUT}, max=100")
        self.end_headers()
        if self.command != "HEAD" and code not in (204, 304):
            self.wfile.write(corps)

    def lire_corps(self) -> bytes:
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def cookies(self) -> dict:
        d = {}
        for part in (self.headers.get("Cookie") or "").split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                d[k.strip()] = v.strip()
        return d

    # ------------------------------------------------------------- aiguillage
    def do_GET(self):
        self.traiter()

    def do_HEAD(self):
        self.traiter()

    def do_POST(self):
        self.traiter()

    def do_PUT(self):
        self.traiter()

    def do_DELETE(self):
        self.traiter()

    def do_OPTIONS(self):
        self.traiter()

    def traiter(self):
        if self.mode_proxy:
            return self.proxy()
        # HTTP/1.1 : Host obligatoire (RFC 9112 §3.2)
        if self.request_version == "HTTP/1.1" and not self.headers.get("Host"):
            return self.envoyer(400, page("400 Bad Request",
                                          "<p>Requête HTTP/1.1 sans en-tête <code>Host</code> : refusée.</p>"))
        hote = (self.headers.get("Host") or "").split(":")[0]
        if hote.startswith("site2."):
            return self.envoyer(200, page("Site 2 (hôte virtuel)",
                                          f"<p>Même serveur, même IP, mais l'en-tête <code>Host: "
                                          f"{html.escape(self.headers.get('Host'))}</code> a sélectionné un autre "
                                          "site — exactement comme les <code>VirtualHost</code> Apache du TP2.</p>"))
        chemin = self.path.split("?", 1)[0]
        route = ROUTES.get(chemin)
        if route is None and chemin.startswith("/prive"):
            route = Gestionnaire.r_prive
        if route is None:
            return self.envoyer(404, page("404 Not Found", f"<p>La ressource <code>{html.escape(chemin)}</code> "
                                                           "n'existe pas sur ce serveur.</p>"))
        route(self)

    # ------------------------------------------------------------- routes
    def r_accueil(self):
        self.envoyer(200, ACCUEIL)

    def r_static(self):
        chemin = self.path.split("?", 1)[0]
        corps, type_ = {"/static/vert.png": (IMG_VERTE, "image/png"),
                        "/static/bleu.png": (IMG_BLEUE, "image/png"),
                        "/static/orange.png": (IMG_ORANGE, "image/png"),
                        "/static/style.css": (CSS, "text/css")}[chemin]
        etag = '"' + hashlib.md5(corps).hexdigest()[:12] + '"'
        if self.headers.get("If-None-Match") == etag:
            return self.envoyer(304, None, en_tetes=[("ETag", etag), ("Cache-Control", "max-age=60")])
        self.envoyer(200, corps, type_, [("ETag", etag), ("Cache-Control", "max-age=60")])

    def r_cible(self):
        self.envoyer(200, page("Page cible", "<p>Vous êtes arrivé ici après une redirection.</p>"))

    def r_redirection(self):
        self.envoyer(302, page("302", "<p>Déplacé vers /cible</p>"), en_tetes=[("Location", "/cible")])

    def r_permanent(self):
        self.envoyer(301, page("301", "<p>Déplacé vers /cible</p>"), en_tetes=[("Location", "/cible")])

    def r_chaine(self):
        etape = int(self.path.split("n=")[1]) if "n=" in self.path else 1
        if etape >= 3:
            return self.envoyer(302, b"", en_tetes=[("Location", "/cible")])
        self.envoyer(307, b"", en_tetes=[("Location", f"/chaine?n={etape + 1}")])

    def r_boucle(self):
        self.envoyer(302, b"", en_tetes=[("Location", "/boucle2")])

    def r_boucle2(self):
        self.envoyer(302, b"", en_tetes=[("Location", "/boucle")])

    def r_creer(self):
        if self.command != "POST":
            return self.envoyer(200, page("Créer une ressource",
                                          "<p>Choisissez la méthode <b>POST</b> dans la barre d'adresse, "
                                          "écrivez un corps (ex. <code>nom=olive&prix=20</code>) puis Aller.</p>"))
        corps = self.lire_corps()
        COMPTEUR["n"] += 1
        rid = COMPTEUR["n"]
        self.envoyer(201, page("201 Created", f"<p>Ressource n°{rid} créée avec : "
                                              f"<code>{html.escape(corps.decode('utf-8', 'replace'))}</code></p>"),
                     en_tetes=[("Location", f"/ressources/{rid}")])

    def r_formulaire(self):
        if self.command == "POST":
            self.lire_corps()
            return self.envoyer(303, b"", en_tetes=[("Location", "/merci")])
        self.envoyer(200, page("Formulaire", "<p>Envoyez un POST ici : le serveur répondra 303 See Other, "
                                             "et le navigateur ira chercher /merci en GET.</p>"))

    def r_merci(self):
        self.envoyer(200, page("Merci", "<p>Page obtenue en GET après le 303.</p>"))

    def r_vide(self):
        self.envoyer(204, None)

    def r_fichier(self):
        rng = self.headers.get("Range")
        total = len(FICHIER_LONG)
        base = [("Accept-Ranges", "bytes"), ("Last-Modified", formatdate(DEMARRAGE, usegmt=True))]
        if rng and rng.startswith("bytes="):
            debut_txt, _, fin_txt = rng[6:].partition("-")
            try:
                debut = int(debut_txt) if debut_txt else total - int(fin_txt)
                fin = int(fin_txt) if (fin_txt and debut_txt) else total - 1
            except ValueError:
                debut, fin = total, total
            if debut >= total or debut > fin:
                return self.envoyer(416, b"", "text/plain", base + [("Content-Range", f"bytes */{total}")])
            fin = min(fin, total - 1)
            return self.envoyer(206, FICHIER_LONG[debut:fin + 1], "text/plain; charset=utf-8",
                                 base + [("Content-Range", f"bytes {debut}-{fin}/{total}")])
        self.envoyer(200, FICHIER_LONG, "text/plain; charset=utf-8", base)

    def r_prive(self):
        attendu = "Basic " + base64.b64encode(f"{LOGIN}:{MOT_DE_PASSE}".encode()).decode()
        if self.headers.get("Authorization") != attendu:
            return self.envoyer(401, page("401 Unauthorized", "<p>Authentification requise.</p>"),
                                en_tetes=[("WWW-Authenticate", 'Basic realm="Zone privee ISIMS"')])
        self.envoyer(200, page("Zone privée", f"<p>Bienvenue <b>{LOGIN}</b> ! Cette page est protégée comme "
                                              "un dossier <code>.htaccess</code> + <code>htpasswd</code> (TP3).</p>"
                                              "<p><a href='/prive/secret.html'>Autre page privée</a> : le "
                                              "navigateur renverra Authorization tout seul.</p>"))

    def r_interdit(self):
        self.envoyer(403, page("403 Forbidden", "<p>Accès refusé (ex. <code>Require all denied</code>).</p>"))

    def r_erreur(self):
        self.envoyer(500, page("500 Internal Server Error", "<p>Le script côté serveur a planté.</p>"))

    def r_methode(self):
        if self.command not in ("GET", "HEAD"):
            return self.envoyer(405, page("405", "<p>Méthode non autorisée.</p>"), en_tetes=[("Allow", "GET, HEAD")])
        self.envoyer(200, page("Méthodes", "<p>Seuls GET et HEAD sont acceptés ici.</p>"))

    def r_cache(self):
        version = int(time.time() // 60)  # le contenu change chaque minute
        etag = f'"v{version}"'
        en_tetes = [("Cache-Control", "max-age=30"), ("ETag", etag)]
        if self.headers.get("If-None-Match") == etag:
            return self.envoyer(304, None, en_tetes=en_tetes)
        self.envoyer(200, page("Ressource cachable", f"<p>Générée à {time.strftime('%H:%M:%S')}. "
                                                     "Fraîche 30 s (max-age=30), puis revalidée avec ETag.</p>"),
                     en_tetes=en_tetes)

    def r_revalider(self):
        lm = formatdate(DEMARRAGE, usegmt=True)
        en_tetes = [("Cache-Control", "no-cache"), ("Last-Modified", lm)]
        if self.headers.get("If-Modified-Since") == lm:
            return self.envoyer(304, None, en_tetes=en_tetes)
        self.envoyer(200, page("Revalidation", f"<p>Last-Modified : {lm}. Avec <code>no-cache</code>, le navigateur "
                                               "doit TOUJOURS redemander, mais il reçoit 304 si rien n'a changé.</p>"),
                     en_tetes=en_tetes)

    def r_expires(self):
        exp = formatdate(time.time() + 45 * 86400, usegmt=True)
        self.envoyer(200, page("Expires", f"<p>Expires: {exp} (dans 45 jours, comme l'exercice du cours).</p>"),
                     en_tetes=[("Expires", exp), ("Date", formatdate(time.time(), usegmt=True))])

    def r_nostore(self):
        self.envoyer(200, page("no-store", "<p>Cette page ne doit jamais être mise en cache.</p>"),
                     en_tetes=[("Cache-Control", "no-store")])

    def r_chunked(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        if self.command == "HEAD":
            return
        morceaux = [b"<!DOCTYPE html><html><head><meta charset='utf-8'><title>Chunked</title></head><body>",
                    "<h1>Transfer-Encoding: chunked</h1>".encode()]
        morceaux += [f"<p>Morceau n°{i} envoyé à {time.strftime('%H:%M:%S')}</p>".encode() for i in range(1, 6)]
        morceaux.append(b"</body></html>")
        for m in morceaux:
            self.wfile.write(f"{len(m):x}\r\n".encode() + m + b"\r\n")
            self.wfile.flush()
            time.sleep(0.15)
        self.wfile.write(b"0\r\n\r\n")

    def r_gzip(self):
        contenu = page("Gzip", "<p>" + "Texte très répétitif pour bien compresser. " * 80 + "</p>")
        if "gzip" in (self.headers.get("Accept-Encoding") or ""):
            return self.envoyer(200, gzip.compress(contenu), en_tetes=[("Content-Encoding", "gzip"),
                                                                     ("Vary", "Accept-Encoding")])
        self.envoyer(200, contenu, en_tetes=[("Vary", "Accept-Encoding")])

    def r_cookie(self):
        self.envoyer(200, page("Cookies déposés", "<p>Le serveur a envoyé 3 en-têtes Set-Cookie. "
                                                  "<a href='/cookie/voir'>Voir ce que le navigateur renvoie</a>.</p>"),
                     en_tetes=[("Set-Cookie", "session=abc123; Path=/; HttpOnly"),
                               ("Set-Cookie", "langue=fr; Path=/; Max-Age=3600"),
                               ("Set-Cookie", "jeton=XYZ; Path=/; Secure; HttpOnly; SameSite=Strict")])

    def r_cookie_voir(self):
        c = self.cookies()
        self.envoyer(200, page("Cookies reçus par le serveur",
                               f"<p>En-tête Cookie reçu : <code>{html.escape(self.headers.get('Cookie') or '(aucun)')}"
                               f"</code></p><p>Le cookie <b>jeton</b> (Secure) n'apparaît pas en http.</p>"
                               f"<pre>{html.escape(json.dumps(c, indent=2))}</pre>"))

    def r_cookie_supprimer(self):
        self.envoyer(200, page("Cookies supprimés", "<p>Max-Age=0 : le navigateur doit les effacer.</p>"),
                     en_tetes=[("Set-Cookie", "session=; Path=/; Max-Age=0"),
                               ("Set-Cookie", "langue=; Path=/; Max-Age=0")])

    def r_fermer(self):
        self.close_connection = True
        self.envoyer(200, page("Connection: close", "<p>Le serveur ferme la connexion après cette réponse.</p>"),
                     en_tetes=[("Connection", "close")])

    def r_sans_longueur(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(page("Sans Content-Length", "<p>Ni Content-Length ni chunked : la fin du corps est "
                                                     "signalée par la fermeture de la connexion.</p>"))
        self.close_connection = True

    def r_entetes(self):
        lignes = "".join(f"<tr><td><b>{html.escape(k)}</b></td><td>{html.escape(v)}</td></tr>"
                         for k, v in self.headers.items())
        self.envoyer(200, page("En-têtes reçus par le serveur",
                               f"<p><code>{html.escape(self.requestline)}</code></p>"
                               f"<table border='1' cellpadding='4'>{lignes}</table>"))

    def r_ressource(self):
        self.envoyer(200, page("Ressource", f"<p>Ressource {html.escape(self.path)}</p>"))

    # ------------------------------------------------------------- proxy
    def proxy(self):
        import http.client  # utilisé seulement par le PROXY de démo, jamais par le navigateur
        attendu = "Basic " + base64.b64encode(f"{PROXY_LOGIN}:{PROXY_MDP}".encode()).decode()
        if self.headers.get("Proxy-Authorization") != attendu:
            return self.envoyer(407, page("407 Proxy Authentication Required",
                                          "<p>Le proxy exige une authentification.</p>"),
                                en_tetes=[("Proxy-Authenticate", 'Basic realm="Proxy ISIMS"')])
        if not self.path.startswith("http://"):
            return self.envoyer(400, page("400", "<p>Un proxy attend une URL complète (absolute-form).</p>"))
        reste = self.path[7:]
        hote_port, _, chemin = reste.partition("/")
        hote, _, port = hote_port.partition(":")
        en_tetes = {k: v for k, v in self.headers.items()
                    if k.lower() not in ("proxy-authorization", "proxy-connection", "connection", "keep-alive")}
        try:
            c = http.client.HTTPConnection(hote, int(port or 80), timeout=10)
            c.request(self.command, "/" + chemin, body=self.lire_corps() or None, headers=en_tetes)
            r = c.getresponse()
            corps = r.read()
            h = [(k, v) for k, v in r.getheaders()
                 if k.lower() not in ("content-length", "transfer-encoding", "connection", "keep-alive")]
            h.append(("Via", "1.1 proxy-demo-isims"))
            type_ = r.getheader("Content-Type") or "application/octet-stream"
            h = [x for x in h if x[0].lower() != "content-type"]
            self.envoyer(r.status, corps, type_, h, r.reason)
        except OSError as e:
            self.envoyer(502, page("502 Bad Gateway", f"<p>Le proxy n'a pas pu joindre {html.escape(hote)} : "
                                                      f"{html.escape(str(e))}</p>"))


ROUTES = {
    "/": Gestionnaire.r_accueil, "/index.html": Gestionnaire.r_accueil,
    "/static/vert.png": Gestionnaire.r_static, "/static/bleu.png": Gestionnaire.r_static,
    "/static/orange.png": Gestionnaire.r_static, "/static/style.css": Gestionnaire.r_static,
    "/cible": Gestionnaire.r_cible, "/redirection": Gestionnaire.r_redirection,
    "/permanent": Gestionnaire.r_permanent, "/chaine": Gestionnaire.r_chaine,
    "/boucle": Gestionnaire.r_boucle, "/boucle2": Gestionnaire.r_boucle2,
    "/creer": Gestionnaire.r_creer, "/formulaire": Gestionnaire.r_formulaire, "/merci": Gestionnaire.r_merci,
    "/vide": Gestionnaire.r_vide, "/fichier.txt": Gestionnaire.r_fichier,
    "/interdit": Gestionnaire.r_interdit, "/erreur": Gestionnaire.r_erreur, "/methode": Gestionnaire.r_methode,
    "/cache": Gestionnaire.r_cache, "/revalider": Gestionnaire.r_revalider, "/expires": Gestionnaire.r_expires,
    "/no-store": Gestionnaire.r_nostore, "/chunked": Gestionnaire.r_chunked, "/gzip": Gestionnaire.r_gzip,
    "/cookie": Gestionnaire.r_cookie, "/cookie/voir": Gestionnaire.r_cookie_voir,
    "/cookie/supprimer": Gestionnaire.r_cookie_supprimer, "/fermer": Gestionnaire.r_fermer,
    "/sans-longueur": Gestionnaire.r_sans_longueur, "/entetes": Gestionnaire.r_entetes,
}
for _i in range(1, 100):
    ROUTES[f"/ressources/{_i}"] = Gestionnaire.r_ressource


class GestionnaireProxy(Gestionnaire):
    mode_proxy = True


def certificat_autosigne(dossier: str):
    if not shutil.which("openssl"):
        return None
    cert, cle = os.path.join(dossier, "cert.pem"), os.path.join(dossier, "cle.pem")
    if not os.path.exists(cert):
        r = subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "365",
                            "-keyout", cle, "-out", cert, "-subj", "/C=TN/O=ISIMS Demo/CN=localhost"],
                           capture_output=True)
        if r.returncode != 0:
            return None
    return cert, cle


def lancer(serveur, nom):
    t = threading.Thread(target=serveur.serve_forever, name=nom, daemon=True)
    t.start()
    return t


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=8080)
    p.add_argument("--port-https", type=int, default=8443)
    p.add_argument("--port-proxy", type=int, default=8081)
    p.add_argument("--hote", default="127.0.0.1")
    a = p.parse_args()

    ThreadingHTTPServer.daemon_threads = True
    web = ThreadingHTTPServer((a.hote, a.port), Gestionnaire)
    lancer(web, "web")
    print(f"HTTP   : http://localhost:{a.port}/")

    dossier = os.path.join(os.path.dirname(os.path.abspath(__file__)), "certs")
    os.makedirs(dossier, exist_ok=True)
    cc = certificat_autosigne(dossier)
    if cc:
        https = ThreadingHTTPServer((a.hote, a.port_https), Gestionnaire)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(*cc)
        https.socket = ctx.wrap_socket(https.socket, server_side=True)
        lancer(https, "https")
        print(f"HTTPS  : https://localhost:{a.port_https}/   (certificat auto-signé)")
    else:
        print("HTTPS  : désactivé (openssl introuvable)")

    proxy = ThreadingHTTPServer((a.hote, a.port_proxy), GestionnaireProxy)
    lancer(proxy, "proxy")
    print(f"Proxy  : {a.hote}:{a.port_proxy}   (login {PROXY_LOGIN} / {PROXY_MDP})")
    print(f"Zone privée : {LOGIN} / {MOT_DE_PASSE}\nCtrl+C pour arrêter.")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        print("\nArrêt.")


if __name__ == "__main__":
    main()
