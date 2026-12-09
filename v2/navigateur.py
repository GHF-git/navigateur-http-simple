"""Navigateur HTTP/1.1 — version simple mais COMPLÈTE (un seul fichier).

Même style que la version simple (pas de couleurs, widgets de base), avec toutes les fonctions :
Keep-Alive, Content-Length / chunked / fermeture, gzip, redirections, cookies, cache (304),
authentification Basic, GET / HEAD / POST, images, HTTPS.

Aucune bibliothèque HTTP : seulement socket (réseau), ssl (https), zlib (gzip), base64 (auth),
et PySide6 pour la fenêtre.

Lancer :  python3 navigateur.py
"""

import base64
import re
import socket
import ssl
import sys
import time
import zlib

from PySide6.QtGui import QImage
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QHBoxLayout, QInputDialog, QLineEdit,
                               QPlainTextEdit, QPushButton, QSplitter, QTabWidget, QTextBrowser,
                               QVBoxLayout, QWidget)

KEEP_ALIVE = True          # case à cocher « Keep-Alive » dans la fenêtre
connexions = {}            # (schéma, hôte, port) -> socket ouverte, gardée pour les requêtes suivantes
cookies = {}               # hôte -> {nom: (valeur, secure)}
cache = {}                 # url -> {"reponse": ..., "etag": ..., "last_modified": ..., "expire": ...}
identifiants = {}          # hôte -> "Basic xxxx" (après une connexion réussie)


# ============================================================ 1. URL
def analyser_url(url):
    """'http://localhost:8080/page?x=1' → ('http', 'localhost', 8080, '/page?x=1')"""
    if "://" not in url:
        url = "http://" + url
    schema, reste = url.split("://", 1)
    if "/" in reste:
        hote_port, chemin = reste.split("/", 1)
        chemin = "/" + chemin
    else:
        hote_port, chemin = reste, "/"
    chemin = chemin.split("#")[0]                    # le fragment (#…) n'est jamais envoyé
    if ":" in hote_port:
        hote, port = hote_port.split(":")
        port = int(port)
    else:
        hote, port = hote_port, (443 if schema == "https" else 80)
    return schema, hote, port, chemin


def url_absolue(base, lien):
    """Transforme un lien relatif (/page, page.html) en adresse complète."""
    if "://" in lien:
        return lien
    schema, hote, port, chemin = analyser_url(base)
    if lien.startswith("/"):
        return f"{schema}://{hote}:{port}{lien}"
    dossier = chemin.split("?")[0].rsplit("/", 1)[0]
    return f"{schema}://{hote}:{port}{dossier}/{lien}"


# ============================================================ 2. CONNEXION (DNS, TCP, TLS, Keep-Alive)
def obtenir_connexion(schema, hote, port, etapes):
    cle = (schema, hote, port)
    if KEEP_ALIVE and cle in connexions:
        etapes.append(f"KEEP-ALIVE : on réutilise la connexion déjà ouverte vers {hote}:{port} (pas de DNS ni TCP)")
        return connexions[cle]

    adresses = [info[4][0] for info in socket.getaddrinfo(hote, port, type=socket.SOCK_STREAM)]
    etapes.append(f"DNS        : {hote} → {', '.join(dict.fromkeys(adresses))}")

    sock = None
    for ip in dict.fromkeys(adresses):               # on essaie chaque adresse (IPv6 puis IPv4…)
        try:
            sock = socket.create_connection((ip, port), timeout=10)
            etapes.append(f"TCP        : connecté à {ip}:{port}")
            break
        except OSError as e:
            etapes.append(f"TCP        : échec vers {ip} ({e}), adresse suivante…")
    if sock is None:
        raise ConnectionError(f"impossible de se connecter à {hote}:{port}")

    if schema == "https":
        sock = ssl.create_default_context().wrap_socket(sock, server_hostname=hote)
        certificat = dict(x[0] for x in sock.getpeercert()["subject"])
        etapes.append(f"TLS        : {sock.version()}, {sock.cipher()[0]}, certificat de {certificat.get('commonName')}")
    else:
        etapes.append("TLS        : aucun (http = non chiffré)")

    connexions[cle] = sock
    return sock


def fermer_connexion(schema, hote, port):
    sock = connexions.pop((schema, hote, port), None)
    if sock:
        sock.close()


# ============================================================ 3. ENVOYER LA REQUÊTE
def construire_requete(methode, chemin, hote, port, en_tetes_sup, corps):
    """La requête HTTP/1.1 est du texte : ligne de requête, en-têtes, ligne vide, corps."""
    lignes = [f"{methode} {chemin} HTTP/1.1",
              f"Host: {hote}" + (f":{port}" if port not in (80, 443) else ""),   # obligatoire en 1.1
              "User-Agent: NavigateurV2/1.0",
              "Accept-Encoding: gzip",                                         # on sait décompresser gzip
              "Connection: " + ("keep-alive" if KEEP_ALIVE else "close")]
    lignes += [f"{nom}: {valeur}" for nom, valeur in en_tetes_sup]
    if corps:
        lignes += ["Content-Type: application/x-www-form-urlencoded", f"Content-Length: {len(corps)}"]
    return ("\r\n".join(lignes) + "\r\n\r\n").encode() + (corps or b"")


# ============================================================ 4. LIRE LA RÉPONSE
def lire_reponse(sock, methode, etapes):
    f = sock.makefile("rb")
    ligne_statut = f.readline().decode("latin-1").strip()            # ex. HTTP/1.1 200 OK
    if not ligne_statut:
        raise ConnectionError("le serveur a fermé la connexion sans répondre")
    en_tetes, set_cookies, brut = {}, [], ligne_statut + "\r\n"
    while True:                                                       # en-têtes jusqu'à la ligne vide
        ligne = f.readline().decode("latin-1")
        brut += ligne
        if ligne in ("\r\n", "\n", ""):
            break
        nom, _, valeur = ligne.partition(":")
        if nom.lower() == "set-cookie":
            set_cookies.append(valeur.strip())
        en_tetes[nom.strip().lower()] = valeur.strip()
    code = int(ligne_statut.split()[1])
    etapes.append(f"STATUT     : {ligne_statut}")

    # Où s'arrête le corps ? C'est LA question de HTTP/1.1.
    if methode == "HEAD" or code in (204, 304):
        corps = b""
        etapes.append("CORPS      : aucun (HEAD, 204 ou 304)")
    elif en_tetes.get("transfer-encoding") == "chunked":
        corps, tailles = b"", []
        while True:
            taille = int(f.readline().split(b";")[0], 16)            # taille en hexadécimal
            if taille == 0:
                f.readline()
                break
            corps += f.read(taille)
            f.readline()                                              # le \r\n après les données
            tailles.append(taille)
        etapes.append(f"CORPS      : chunked, {len(tailles)} morceaux de {tailles} octets")
    elif "content-length" in en_tetes:
        corps = f.read(int(en_tetes["content-length"]))
        etapes.append(f"CORPS      : Content-Length = {len(corps)} octets lus exactement")
    else:
        corps = f.read()
        etapes.append(f"CORPS      : lu jusqu'à la fermeture ({len(corps)} octets)")

    if en_tetes.get("content-encoding") == "gzip":
        taille_fil = len(corps)
        corps = zlib.decompress(corps, 16 + zlib.MAX_WBITS)
        etapes.append(f"GZIP       : {taille_fil} octets reçus → {len(corps)} octets après décompression")
    return code, ligne_statut, en_tetes, set_cookies, corps, brut


# ============================================================ 5. COOKIES
def recevoir_cookies(hote, liste, etapes):
    for texte in liste:                                   # ex. "session=abc; Path=/; HttpOnly; Secure"
        parties = [p.strip() for p in texte.split(";")]
        nom, _, valeur = parties[0].partition("=")
        options = [p.lower() for p in parties[1:]]
        if "max-age=0" in options:
            cookies.get(hote, {}).pop(nom, None)
            etapes.append(f"COOKIE     : « {nom} » supprimé par le serveur (Max-Age=0)")
            continue
        cookies.setdefault(hote, {})[nom] = (valeur, "secure" in options)
        etapes.append(f"COOKIE     : reçu {nom}={valeur}" + ("  [Secure]" if "secure" in options else ""))


def entete_cookie(schema, hote, etapes):
    a_envoyer = []
    for nom, (valeur, secure) in cookies.get(hote, {}).items():
        if secure and schema != "https":
            etapes.append(f"COOKIE     : « {nom} » est Secure → PAS envoyé en http")
        else:
            a_envoyer.append(f"{nom}={valeur}")
    return "; ".join(a_envoyer)


# ============================================================ 6. CACHE
def duree_de_vie(en_tetes):
    """Cache-Control: max-age=30 → 30 secondes. None = pas de durée → il faudra revalider."""
    m = re.search(r"max-age=(\d+)", en_tetes.get("cache-control", ""))
    return int(m.group(1)) if m else None


def mettre_en_cache(url, reponse, etapes):
    en_tetes = reponse["en_tetes"]
    if "no-store" in en_tetes.get("cache-control", ""):
        etapes.append("CACHE      : no-store → pas mis en cache")
        return
    duree = duree_de_vie(en_tetes)
    if duree is None and "etag" not in en_tetes and "last-modified" not in en_tetes:
        return
    cache[url] = {"reponse": reponse, "etag": en_tetes.get("etag"), "last_modified": en_tetes.get("last-modified"),
                  "expire": time.time() + duree if duree else 0}
    etapes.append("CACHE      : réponse gardée" + (f", fraîche pendant {duree} s" if duree else ", à revalider"))


# ============================================================ 7. UNE REQUÊTE COMPLÈTE
def demander_identifiants(hote, zone):
    """Remplacée par la fenêtre (boîte de dialogue). Renvoie (utilisateur, mot_de_passe) ou None."""
    return None


def requete_http(methode, url, corps, etapes):
    schema, hote, port, chemin = analyser_url(url)
    etapes.append(f"URL        : schéma={schema} hôte={hote} port={port} chemin={chemin}")

    # 7a. Le cache peut éviter la requête, ou la rendre conditionnelle
    en_tetes_sup = []
    entree = cache.get(url) if methode == "GET" else None
    if entree and time.time() < entree["expire"]:
        etapes.append(f"CACHE      : copie encore fraîche ({entree['expire'] - time.time():.0f} s) → AUCUNE requête réseau")
        return dict(entree["reponse"], requete="(rien envoyé : réponse prise dans le cache)")
    if entree:
        if entree["etag"]:
            en_tetes_sup.append(("If-None-Match", entree["etag"]))
        if entree["last_modified"]:
            en_tetes_sup.append(("If-Modified-Since", entree["last_modified"]))
        etapes.append("CACHE      : copie à revalider → requête conditionnelle (If-None-Match / If-Modified-Since)")

    # 7b. Cookies et identifiants déjà connus
    cookie = entete_cookie(schema, hote, etapes)
    if cookie:
        en_tetes_sup.append(("Cookie", cookie))
        etapes.append(f"COOKIE     : envoi de « {cookie} »")
    if hote in identifiants:
        en_tetes_sup.append(("Authorization", identifiants[hote]))

    # 7c. Envoi + lecture (si une connexion Keep-Alive a été fermée par le serveur, on réessaie une fois)
    requete = construire_requete(methode, chemin, hote, port, en_tetes_sup, corps)
    for essai in (1, 2):
        sock = obtenir_connexion(schema, hote, port, etapes)
        try:
            sock.sendall(requete)
            etapes.append(f"ENVOI      : {len(requete)} octets")
            code, ligne_statut, en_tetes, set_cookies, corps_rep, brut = lire_reponse(sock, methode, etapes)
            break
        except (ConnectionError, OSError):
            fermer_connexion(schema, hote, port)
            if essai == 2:
                raise
            etapes.append("KEEP-ALIVE : le serveur avait fermé la connexion → nouvelle connexion")

    if not KEEP_ALIVE or en_tetes.get("connection", "").lower() == "close":
        fermer_connexion(schema, hote, port)
        etapes.append("CONNEXION  : fermée")
    else:
        etapes.append("CONNEXION  : gardée ouverte pour la prochaine requête (Keep-Alive)")

    recevoir_cookies(hote, set_cookies, etapes)
    reponse = {"code": code, "statut": ligne_statut, "en_tetes": en_tetes, "corps": corps_rep,
               "requete": requete.decode("latin-1"), "reponse_brute": brut}

    # 7d. 304 : le serveur dit « rien n'a changé » → on prend la copie du cache
    if code == 304 and entree:
        etapes.append("CACHE      : 304 Not Modified → on affiche la copie gardée en cache")
        entree["expire"] = time.time() + (duree_de_vie(en_tetes) or 0)
        return dict(entree["reponse"], requete=reponse["requete"], reponse_brute=brut)
    if methode == "GET" and code == 200:
        mettre_en_cache(url, reponse, etapes)
    return reponse


# ============================================================ 8. NAVIGUER (redirections + authentification)
def naviguer(methode, url, corps, etapes):
    for _ in range(10):
        etapes.append(f"──────── {methode} {url}")
        rep = requete_http(methode, url, corps, etapes)
        code, en_tetes = rep["code"], rep["en_tetes"]

        if code in (301, 302, 303, 307, 308) and "location" in en_tetes:
            url = url_absolue(url, en_tetes["location"])
            if code == 303 or (code in (301, 302) and methode == "POST"):
                methode, corps = "GET", None                      # après un POST on revient en GET
            etapes.append(f"REDIRECTION: {code} → {url}")
            continue

        defi = en_tetes.get("www-authenticate", "")
        _, hote, _, _ = analyser_url(url)
        if code == 401 and defi.startswith("Basic") and hote not in identifiants:
            zone = re.search(r'realm="([^"]*)"', defi)
            etapes.append(f"AUTH       : 401, le serveur demande un login (zone « {zone.group(1) if zone else ''} »)")
            reponse_utilisateur = demander_identifiants(hote, zone.group(1) if zone else "")
            if reponse_utilisateur:
                jeton = base64.b64encode(f"{reponse_utilisateur[0]}:{reponse_utilisateur[1]}".encode()).decode()
                identifiants[hote] = "Basic " + jeton
                etapes.append(f"AUTH       : Authorization: Basic {jeton}  (Base64, PAS chiffré !)")
                continue
        elif code == 401 and hote in identifiants:
            del identifiants[hote]                               # mauvais mot de passe : on l'oublie
            etapes.append("AUTH       : identifiants refusés")
        return url, rep
    raise Exception("trop de redirections (boucle ?)")


def charger_images(url, html, etapes):
    """Télécharge les <img src=…> de la page (avec Keep-Alive, toutes passent par la même connexion)."""
    images = {}
    for src in dict.fromkeys(re.findall(r'<img[^>]+src="([^"]+)"', html)):
        etapes.append(f"──────── image {src}")
        rep = requete_http("GET", url_absolue(url, src), None, etapes)
        images[src] = rep["corps"]
    return images


# ============================================================ 9. LA FENÊTRE
class Page(QTextBrowser):
    """Zone qui affiche le HTML ; les images viennent de NOS téléchargements, jamais du réseau."""
    images = {}

    def loadResource(self, type_, url):
        donnees = self.images.get(url.toString())
        return QImage.fromData(donnees) if donnees else None


class Navigateur(QWidget):
    def __init__(self):
        super().__init__()
        global demander_identifiants
        demander_identifiants = self.boite_identifiants
        self.setWindowTitle("Navigateur HTTP/1.1 — version 2")
        self.resize(1300, 800)
        self.historique = []

        self.retour = QPushButton("◀")
        self.methode = QComboBox()
        self.methode.addItems(["GET", "HEAD", "POST"])
        self.adresse = QLineEdit("http://localhost:8080/")
        self.corps = QLineEdit()
        self.corps.setPlaceholderText("corps du POST (ex. nom=olive&prix=20)")
        self.keep_alive = QCheckBox("Keep-Alive")
        self.keep_alive.setChecked(True)
        bouton = QPushButton("Aller")
        self.page = Page()
        self.etapes, self.requete, self.reponse, self.memoire = (QPlainTextEdit() for _ in range(4))
        for zone in (self.etapes, self.requete, self.reponse, self.memoire):
            zone.setReadOnly(True)
            zone.setStyleSheet("font-family: Menlo, Consolas, monospace; font-size: 13px;")

        onglets = QTabWidget()
        onglets.addTab(self.etapes, "Étapes")
        onglets.addTab(self.requete, "Requête envoyée")
        onglets.addTab(self.reponse, "Réponse reçue")
        onglets.addTab(self.memoire, "Cookies et cache")

        barre = QHBoxLayout()
        for w in (self.retour, self.methode, self.adresse, self.corps, self.keep_alive, bouton):
            barre.addWidget(w)
        separation = QSplitter()
        separation.addWidget(self.page)
        separation.addWidget(onglets)
        disposition = QVBoxLayout(self)
        disposition.addLayout(barre)
        disposition.addWidget(separation)

        bouton.clicked.connect(self.charger)
        self.adresse.returnPressed.connect(self.charger)
        self.retour.clicked.connect(self.revenir)
        self.page.setOpenLinks(False)
        self.page.anchorClicked.connect(self.clic_lien)

    def boite_identifiants(self, hote, zone):
        utilisateur, ok = QInputDialog.getText(self, "Authentification", f"{hote} — zone « {zone} »\nUtilisateur :")
        if not ok:
            return None
        mot_de_passe, ok = QInputDialog.getText(self, "Authentification", "Mot de passe :", QLineEdit.Password)
        return (utilisateur, mot_de_passe) if ok else None

    def charger(self):
        global KEEP_ALIVE
        KEEP_ALIVE = self.keep_alive.isChecked()
        methode = self.methode.currentText()
        corps = self.corps.text().encode() if methode == "POST" else None
        etapes = []
        try:
            url, rep = naviguer(methode, self.adresse.text(), corps, etapes)
            self.adresse.setText(url)
            if not self.historique or self.historique[-1] != url:
                self.historique.append(url)
            html = rep["corps"].decode("utf-8", errors="replace")
            if methode == "HEAD":
                html = "<h2>HEAD : seulement les en-têtes</h2><pre>" + rep["reponse_brute"] + "</pre>"
            Page.images = charger_images(url, html, etapes) if "<img" in html else {}
            self.page.setHtml(html)
            self.requete.setPlainText(rep["requete"].replace("\r\n", "\\r\\n\n"))
            self.reponse.setPlainText(rep["reponse_brute"].replace("\r\n", "\\r\\n\n"))
        except Exception as erreur:
            etapes.append(f"ERREUR     : {erreur}")
            self.page.setHtml(f"<h2>Impossible d'afficher la page</h2><p>{erreur}</p>")
        self.etapes.setPlainText("\n".join(etapes))
        self.afficher_memoire()

    def afficher_memoire(self):
        lignes = ["COOKIES"]
        for hote, liste in cookies.items():
            for nom, (valeur, secure) in liste.items():
                lignes.append(f"  {hote}  {nom}={valeur}" + ("  [Secure]" if secure else ""))
        lignes += ["", "CACHE"]
        for url, e in cache.items():
            reste = e["expire"] - time.time()
            lignes.append(f"  {url}  " + (f"frais encore {reste:.0f} s" if reste > 0 else "à revalider")
                          + (f"  ETag {e['etag']}" if e["etag"] else ""))
        lignes += ["", "CONNEXIONS OUVERTES"] + [f"  {s}://{h}:{p}" for s, h, p in connexions]
        lignes += ["", "IDENTIFIANTS"] + [f"  {h}" for h in identifiants]
        self.memoire.setPlainText("\n".join(lignes))

    def clic_lien(self, lien):
        self.adresse.setText(url_absolue(self.adresse.text(), lien.toString()))
        self.methode.setCurrentText("GET")
        self.charger()

    def revenir(self):
        if len(self.historique) > 1:
            self.historique.pop()
            self.adresse.setText(self.historique.pop())
            self.methode.setCurrentText("GET")
            self.charger()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    fenetre = Navigateur()
    fenetre.show()
    fenetre.charger()
    sys.exit(app.exec())
