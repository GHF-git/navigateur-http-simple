import base64
import html as html_lib
import re
import socket
import ssl
import sys
import time
import zlib
from email.utils import parsedate_to_datetime

from PySide6.QtGui import QImage
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QTabWidget, QTextBrowser,
                               QVBoxLayout, QWidget)

KEEP_ALIVE = True          # case à cocher « Keep-Alive »
CACHE_ACTIF = True         # case « Désactiver le cache » cochée → False
RECHARGER = False          # bouton ↻ : revalider même une copie encore fraîche (→ 304)
connexions = {}            # (schéma, hôte, port) -> socket ouverte, gardée pour les requêtes suivantes
cookies = {}               # hôte -> {nom: (valeur, secure)}
cache = {}                 # url -> {"reponse": ..., "etag": ..., "last_modified": ..., "expire": ...}
identifiants = {}          # hôte -> "Basic xxxx" (après une connexion réussie)
certificats_acceptes = set()   # hôtes dont l'utilisateur a accepté le certificat non fiable


# ============================================================ 1. URL
def encoder_chemin(chemin):
    """Les espaces et les accents ne peuvent pas voyager tels quels : ' ' → %20, 'é' → %C3%A9."""
    return "".join(c if 32 < ord(c) < 127 else "".join(f"%{o:02X}" for o in c.encode()) for c in chemin)


def analyser_url(url):
    """'http://localhost:8000/page?x=1#haut' → ('http', 'localhost', 8000, '/page?x=1')"""
    url = url.strip()
    if "://" not in url:
        url = "http://" + url
    schema, reste = url.split("://", 1)
    schema = schema.lower()
    if schema not in ("http", "https"):
        raise ValueError(f"schéma « {schema} » non supporté (seulement http et https)")
    fin = min([i for i in (reste.find("/"), reste.find("?"), reste.find("#")) if i != -1], default=len(reste))
    hote_port, chemin = reste[:fin], reste[fin:].split("#")[0]      # le fragment (#…) n'est jamais envoyé
    if not chemin.startswith("/"):
        chemin = "/" + chemin                                         # « ?x=1 » → « /?x=1 »
    defaut = 443 if schema == "https" else 80
    if hote_port.startswith("["):                                     # IPv6 : [::1]:8000
        hote, _, suite = hote_port[1:].partition("]")
        port = int(suite[1:]) if suite.startswith(":") else defaut
    elif ":" in hote_port:
        hote, port = hote_port.rsplit(":", 1)
        port = int(port)
    else:
        hote, port = hote_port, defaut
    if not hote:
        raise ValueError("adresse sans nom de serveur")
    return schema, hote.lower(), port, encoder_chemin(chemin)


def origine(schema, hote, port):
    """http://localhost:8000 (le port par défaut 80/443 n'est pas écrit)."""
    h = f"[{hote}]" if ":" in hote else hote
    return f"{schema}://{h}" + ("" if port == (443 if schema == "https" else 80) else f":{port}")


def url_absolue(base, lien):
    """Transforme un lien de la page (/page, page.html, ../x, ?q=1, #haut) en adresse complète."""
    lien = lien.strip()
    if "://" in lien:
        return lien
    schema, hote, port, chemin = analyser_url(base)
    if lien.startswith("//"):
        return f"{schema}:{lien}"
    debut = origine(schema, hote, port)
    if lien.startswith("/"):
        return debut + lien
    if lien.startswith("?"):
        return debut + chemin.split("?")[0] + lien
    if lien == "" or lien.startswith("#"):
        return debut + chemin + lien
    morceaux = []
    for m in (chemin.split("?")[0].rsplit("/", 1)[0] + "/" + lien).split("/"):
        if m == "..":
            if len(morceaux) > 1:
                morceaux.pop()
        elif m != ".":
            morceaux.append(m)
    return debut + "/".join(morceaux)


# ============================================================ 2. CONNEXION (DNS, TCP, TLS, Keep-Alive)
def accepter_certificat(hote, raison):
    """Remplacée par la fenêtre (question à l'utilisateur). Renvoie True pour continuer quand même."""
    return False


def obtenir_connexion(schema, hote, port, etapes):
    """Renvoie (socket, réutilisée ?)."""
    cle = (schema, hote, port)
    if cle in connexions:
        if KEEP_ALIVE:
            etapes.append(f"KEEP-ALIVE : on réutilise la connexion déjà ouverte vers {hote}:{port} (pas de DNS ni TCP)")
            return connexions[cle], True
        fermer_connexion(schema, hote, port)

    adresses = list(dict.fromkeys(info[4][0] for info in socket.getaddrinfo(hote, port, type=socket.SOCK_STREAM)))
    etapes.append(f"DNS        : {hote} → {', '.join(adresses)}")

    sock = None
    for ip in adresses:                                # on essaie chaque adresse (IPv6, IPv4…)
        try:
            sock = socket.create_connection((ip, port), timeout=10)
            etapes.append(f"TCP        : connecté à {ip}:{port}")
            break
        except OSError as e:
            etapes.append(f"TCP        : échec vers {ip} ({e}), adresse suivante…")
    if sock is None:
        raise ConnectionError(f"impossible de se connecter à {hote}:{port} (serveur arrêté ?)")

    if schema == "https":
        contexte = ssl.create_default_context()
        if hote in certificats_acceptes:
            contexte.check_hostname, contexte.verify_mode = False, ssl.CERT_NONE
        try:
            sock = contexte.wrap_socket(sock, server_hostname=hote)
        except ssl.SSLCertVerificationError as e:
            sock.close()
            etapes.append(f"TLS        : certificat REFUSÉ ({e.verify_message})")
            if not accepter_certificat(hote, e.verify_message):
                raise ConnectionError(f"certificat non fiable pour {hote} : {e.verify_message}")
            certificats_acceptes.add(hote)
            etapes.append("TLS        : l'utilisateur accepte le risque → on continue sans vérifier")
            return obtenir_connexion(schema, hote, port, etapes)
        sujet = dict(x[0] for x in sock.getpeercert().get("subject", ()))
        verifie = f"certificat de {sujet.get('commonName')} vérifié" if sujet else "certificat NON vérifié"
        etapes.append(f"TLS        : {sock.version()}, {sock.cipher()[0]}, {verifie}")
    else:
        etapes.append("TLS        : aucun (http = non chiffré)")

    connexions[cle] = sock
    return sock, False


def fermer_connexion(schema, hote, port):
    sock = connexions.pop((schema, hote, port), None)
    if sock:
        sock.close()


# ============================================================ 3. ENVOYER LA REQUÊTE
def construire_requete(methode, chemin, hote, port, schema, en_tetes_sup, corps):
    """La requête HTTP/1.1 est du texte : ligne de requête, en-têtes, ligne vide, corps."""
    lignes = [f"{methode} {chemin} HTTP/1.1",
              "Host: " + origine(schema, hote, port).split("://")[1],     # obligatoire en HTTP/1.1
              "User-Agent: NavigateurV2/1.0",
              "Accept: */*",
              "Accept-Encoding: gzip",                                       # on sait décompresser gzip
              "Connection: " + ("keep-alive" if KEEP_ALIVE else "close")]
    lignes += [f"{nom}: {valeur}" for nom, valeur in en_tetes_sup]
    if corps is not None:                                                    # un POST, même vide
        lignes += ["Content-Type: application/x-www-form-urlencoded", f"Content-Length: {len(corps)}"]
    return ("\r\n".join(lignes) + "\r\n\r\n").encode() + (corps or b"")


# ============================================================ 4. LIRE LA RÉPONSE
def lire_entetes(f):
    """Lit la ligne de statut puis les en-têtes jusqu'à la ligne vide."""
    ligne_statut = f.readline().decode("latin-1").strip()            # ex. HTTP/1.1 200 OK
    if not ligne_statut:
        raise ConnectionError("le serveur a fermé la connexion sans répondre")
    if not ligne_statut.startswith("HTTP/"):
        raise ConnectionError(f"ce n'est pas une réponse HTTP : {ligne_statut[:40]!r}")
    en_tetes, set_cookies, brut = {}, [], ligne_statut + "\r\n"
    while True:
        ligne = f.readline().decode("latin-1")
        brut += ligne
        if ligne in ("\r\n", "\n", ""):
            break
        nom, _, valeur = ligne.partition(":")
        if nom.strip().lower() == "set-cookie":
            set_cookies.append(valeur.strip())
        en_tetes[nom.strip().lower()] = valeur.strip()
    return ligne_statut, int(ligne_statut.split()[1]), en_tetes, set_cookies, brut


def lire_reponse(sock, methode, etapes):
    f = sock.makefile("rb")
    ligne_statut, code, en_tetes, set_cookies, brut = lire_entetes(f)
    while 100 <= code < 200:                                          # 100 Continue… : réponse intermédiaire
        etapes.append(f"STATUT     : {ligne_statut} (intermédiaire, on attend la vraie réponse)")
        ligne_statut, code, en_tetes, set_cookies, brut = lire_entetes(f)
    etapes.append(f"STATUT     : {ligne_statut}")

    # Où s'arrête le corps ? C'est LA question de HTTP/1.1.
    jusqua_fermeture = False
    if methode == "HEAD" or code in (204, 304):
        corps = b""
        etapes.append("CORPS      : aucun (HEAD, 204 ou 304)")
    elif "chunked" in en_tetes.get("transfer-encoding", "").lower():
        corps, tailles = b"", []
        while True:
            taille = int(f.readline().split(b";")[0].strip() or b"0", 16)    # taille en hexadécimal
            if taille == 0:
                while f.readline() not in (b"\r\n", b"\n", b""):            # en-têtes de fin éventuels
                    pass
                break
            corps += f.read(taille)
            f.readline()                                                     # le \r\n après les données
            tailles.append(taille)
        etapes.append(f"CORPS      : chunked, {len(tailles)} morceaux de {tailles} octets")
    elif "content-length" in en_tetes:
        attendu = int(en_tetes["content-length"])
        corps = f.read(attendu)
        if len(corps) < attendu:
            raise ConnectionError(f"corps incomplet : {len(corps)} octets reçus sur {attendu}")
        etapes.append(f"CORPS      : Content-Length = {len(corps)} octets lus exactement")
    else:
        corps, jusqua_fermeture = f.read(), True
        etapes.append(f"CORPS      : ni longueur ni chunked → lu jusqu'à la fermeture ({len(corps)} octets)")

    if en_tetes.get("content-encoding") == "gzip" and corps:          # un 304 n'a pas de corps
        taille_fil = len(corps)
        corps = zlib.decompress(corps, 16 + zlib.MAX_WBITS)
        etapes.append(f"GZIP       : {taille_fil} octets reçus → {len(corps)} octets après décompression")

    fermer = (jusqua_fermeture or en_tetes.get("connection", "").lower() == "close"
              or (ligne_statut.startswith("HTTP/1.0") and en_tetes.get("connection", "").lower() != "keep-alive"))
    return code, ligne_statut, en_tetes, set_cookies, corps, brut, fermer


def apercu_corps(en_tetes, corps):
    """Le corps tel qu'on l'affiche dans l'onglet « Réponse reçue »."""
    if not corps:
        return ""
    type_ = en_tetes.get("content-type", "")
    if type_.startswith("text/") or "json" in type_ or "xml" in type_ or not type_:
        texte = corps.decode(jeu_de_caracteres(en_tetes), errors="replace")
        return texte[:4000] + (f"\n… ({len(corps)} octets en tout)" if len(texte) > 4000 else "")
    return f"[{len(corps)} octets binaires : {type_}]"


def jeu_de_caracteres(en_tetes):
    m = re.search(r"charset=([\w-]+)", en_tetes.get("content-type", ""), re.I)
    return m.group(1) if m else "utf-8"


# ============================================================ 5. COOKIES
def recevoir_cookies(hote, liste, etapes):
    for texte in liste:                                   # ex. "session=abc; Path=/; HttpOnly; Secure"
        parties = [p.strip() for p in texte.split(";")]
        nom, _, valeur = parties[0].partition("=")
        options = {p.split("=", 1)[0].lower(): p.split("=", 1)[1] if "=" in p else "" for p in parties[1:]}
        expire = options.get("max-age") in ("0",) or options.get("max-age", "").startswith("-")
        if "expires" in options:
            try:
                expire = expire or parsedate_to_datetime(options["expires"]).timestamp() < time.time()
            except (TypeError, ValueError):
                pass
        if expire:
            cookies.get(hote, {}).pop(nom, None)
            etapes.append(f"COOKIE     : « {nom} » supprimé par le serveur (date dépassée / Max-Age=0)")
            continue
        cookies.setdefault(hote, {})[nom] = (valeur, "secure" in options)
        etapes.append(f"COOKIE     : reçu {nom}={valeur}" + ("  [Secure]" if "secure" in options else "")
                      + ("  [HttpOnly]" if "httponly" in options else ""))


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
    """Cache-Control: max-age=30 → 30 secondes. None = pas de durée (no-cache) → il faudra revalider."""
    cc = en_tetes.get("cache-control", "")
    if "no-cache" in cc:
        return None
    m = re.search(r"max-age=(\d+)", cc)
    return int(m.group(1)) if m else None


def en_clair(secondes):
    """1728000 → « 20 j », 90 → « 1 min 30 s »."""
    j, s = divmod(int(secondes), 86400)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    return " ".join(f"{v} {u}" for v, u in ((j, "j"), (h, "h"), (m, "min"), (s, "s")) if v) or "0 s"


def mettre_en_cache(url, reponse, etapes):
    en_tetes = reponse["en_tetes"]
    if "no-store" in en_tetes.get("cache-control", ""):
        etapes.append("CACHE      : no-store → pas mis en cache")
        return
    duree = duree_de_vie(en_tetes)
    if duree is None and "etag" not in en_tetes and "last-modified" not in en_tetes:
        return                                            # rien pour le cache : ni durée ni validateur
    cache[url] = {"reponse": reponse, "etag": en_tetes.get("etag"), "last_modified": en_tetes.get("last-modified"),
                  "expire": time.time() + duree if duree else 0}
    etapes.append("CACHE      : réponse gardée" + (f", fraîche pendant {en_clair(duree)}" if duree
                                                    else ", à revalider à chaque visite (ETag / Last-Modified)"))


# ============================================================ 7. UNE REQUÊTE COMPLÈTE
def demander_identifiants(hote, zone):
    """Remplacée par la fenêtre (boîte de dialogue). Renvoie (utilisateur, mot_de_passe) ou None."""
    return None


def requete_http(methode, url, corps, etapes):
    schema, hote, port, chemin = analyser_url(url)
    etapes.append(f"URL        : schéma={schema} hôte={hote} port={port} chemin={chemin}")

    # 7a. Le cache peut éviter la requête, ou la rendre conditionnelle
    en_tetes_sup = []
    entree = cache.get(url) if methode == "GET" and CACHE_ACTIF else None
    if methode == "POST":
        cache.pop(url, None)                              # un POST modifie la ressource : copie périmée
    if not CACHE_ACTIF:
        en_tetes_sup.append(("Cache-Control", "no-cache"))      # comme « Disable cache » des DevTools
        etapes.append("CACHE      : désactivé → on ignore le cache et on demande une réponse fraîche")
    if entree and time.time() < entree["expire"] and not RECHARGER:
        etapes.append(f"CACHE      : copie encore fraîche (encore {en_clair(entree['expire'] - time.time())})"
                      " → AUCUNE requête réseau")
        return dict(entree["reponse"], requete="(rien envoyé : réponse prise dans le cache)", duree=0,
                    resume=f"{entree['reponse']['statut']}  (copie du cache, aucune requête envoyée)",
                    reponse_brute="(rien reçu : copie gardée en cache, la voici)\n\n" + entree["reponse"]["reponse_brute"])
    if entree and RECHARGER:
        etapes.append("CACHE      : ↻ recharger → on demande au serveur si la copie a changé")
    if entree and (entree["etag"] or entree["last_modified"]):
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

    # 7c. Envoi + lecture. Si une connexion Keep-Alive RÉUTILISÉE était fermée par le serveur, on réessaie
    #     une fois sur une connexion neuve (jamais sur une connexion neuve : un POST ne doit pas partir 2 fois).
    requete = construire_requete(methode, chemin, hote, port, schema, en_tetes_sup, corps)
    debut = time.time()
    for essai in (1, 2):
        sock, reutilisee = obtenir_connexion(schema, hote, port, etapes)
        try:
            sock.sendall(requete)
            etapes.append(f"ENVOI      : {len(requete)} octets")
            code, ligne_statut, en_tetes, set_cookies, corps_rep, brut, fermer = lire_reponse(sock, methode, etapes)
            break
        except (ConnectionError, OSError):
            fermer_connexion(schema, hote, port)
            if not reutilisee or essai == 2:
                raise
            etapes.append("KEEP-ALIVE : le serveur avait fermé cette connexion → on en ouvre une nouvelle")

    if not KEEP_ALIVE or fermer:
        fermer_connexion(schema, hote, port)
        etapes.append("CONNEXION  : fermée" + ("" if not KEEP_ALIVE else " (demandé par le serveur)"))
    else:
        etapes.append("CONNEXION  : gardée ouverte pour la prochaine requête (Keep-Alive)")

    recevoir_cookies(hote, set_cookies, etapes)
    reponse = {"code": code, "statut": ligne_statut, "en_tetes": en_tetes, "corps": corps_rep,
               "duree": time.time() - debut, "requete": requete.decode("latin-1"), "resume": ligne_statut,
               "reponse_brute": brut + apercu_corps(en_tetes, corps_rep)}

    # 7d. 304 : le serveur dit « rien n'a changé » → on prend la copie du cache
    if code == 304 and entree:
        etapes.append("CACHE      : 304 Not Modified → on affiche la copie gardée en cache")
        entree["expire"] = time.time() + (duree_de_vie(en_tetes) or 0)
        return dict(entree["reponse"], requete=reponse["requete"], reponse_brute=brut, duree=reponse["duree"],
                    resume=f"{ligne_statut}  → copie du cache affichée")
    if methode == "GET" and code == 200 and CACHE_ACTIF:
        mettre_en_cache(url, reponse, etapes)
    return reponse


# ============================================================ 8. NAVIGUER (redirections + authentification)
def naviguer(methode, url, corps, etapes):
    requetes, reponses = [], []          # tous les échanges (ex. POST → 303 → GET), pas seulement le dernier
    vues, essais_login = set(), 0
    for _ in range(10):
        etapes.append(f"──────── {methode} {url}")
        rep = requete_http(methode, url, corps, etapes)
        code, en_tetes = rep["code"], rep["en_tetes"]
        requetes.append(rep["requete"])
        reponses.append(rep["reponse_brute"])
        rep = dict(rep, toutes_requetes=requetes, toutes_reponses=reponses)

        if code in (301, 302, 303, 307, 308) and "location" in en_tetes:
            if (methode, url) in vues:
                raise Exception(f"boucle de redirections : on revient sur {url}")
            vues.add((methode, url))
            url = url_absolue(url, en_tetes["location"])
            if code == 303 or (code in (301, 302) and methode == "POST"):
                methode, corps = "GET", None                      # après un POST on revient en GET
            etapes.append(f"REDIRECTION: {code} → {url}")
            continue

        defi = en_tetes.get("www-authenticate", "")
        _, hote, _, _ = analyser_url(url)
        if code == 401 and defi.lower().startswith("basic"):
            if hote in identifiants:
                del identifiants[hote]                            # mauvais mot de passe : on l'oublie
                etapes.append("AUTH       : identifiants refusés par le serveur")
            zone = re.search(r'realm="([^"]*)"', defi)
            zone = zone.group(1) if zone else ""
            etapes.append(f"AUTH       : 401, le serveur demande un login (zone « {zone} »)")
            essais_login += 1
            reponse_utilisateur = demander_identifiants(hote, zone) if essais_login <= 3 else None
            if reponse_utilisateur:
                jeton = base64.b64encode(f"{reponse_utilisateur[0]}:{reponse_utilisateur[1]}".encode()).decode()
                identifiants[hote] = "Basic " + jeton
                etapes.append(f"AUTH       : Authorization: Basic {jeton}  (Base64, PAS chiffré !)")
                continue
            etapes.append("AUTH       : annulé → on affiche la page 401")
        return url, rep
    raise Exception("trop de redirections (plus de 10)")


def charger_images(url, html, etapes):
    """Télécharge les <img src=…> de la page (avec Keep-Alive, toutes passent par la même connexion)."""
    images = {}
    trouvees = re.findall(r"""<img[^>]+src\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s>]+))""", html, re.I)
    for src in dict.fromkeys(a or b or c for a, b, c in trouvees):
        etapes.append(f"──────── image {src}")
        try:
            rep = requete_http("GET", url_absolue(url, src), None, etapes)
            images[src] = rep["corps"] if rep["code"] == 200 else b""
        except Exception as erreur:                       # une image cassée ne casse pas la page
            etapes.append(f"IMAGE      : échec ({erreur})")
    return images


# ============================================================ 9. LA FENÊTRE
def montrer(message):
    """Rend visibles les \r\n de l'en-tête ; le corps (après la ligne vide) est montré tel quel."""
    tete, ligne_vide, corps = message.partition("\r\n\r\n")
    return tete.replace("\r\n", "\\r\\n\n") + ("\\r\\n\n\\r\\n\n" + corps if ligne_vide else "")


class Page(QTextBrowser):
    """Zone qui affiche le HTML ; les images viennent de NOS téléchargements, jamais du réseau."""
    images = {}

    def loadResource(self, type_, url):
        donnees = self.images.get(url.toString())
        return QImage.fromData(donnees) if donnees else None


class Navigateur(QWidget):
    def __init__(self):
        super().__init__()
        global demander_identifiants, accepter_certificat
        demander_identifiants = self.boite_identifiants
        accepter_certificat = self.boite_certificat
        self.setWindowTitle("Navigateur HTTP/1.1 — version 2")
        self.resize(1300, 800)
        self.historique = []

        self.retour = QPushButton("◀")
        self.recharger = QPushButton("↻")
        self.methode = QComboBox()
        self.methode.addItems(["GET", "HEAD", "POST"])
        self.adresse = QLineEdit("http://localhost:8000/")
        self.corps = QLineEdit()
        self.corps.setPlaceholderText("corps du POST (ex. nom=olive&prix=20)")
        self.keep_alive = QCheckBox("Keep-Alive")
        self.keep_alive.setChecked(True)
        self.sans_cache = QCheckBox("Désactiver le cache")
        vider = QPushButton("Vider le cache")
        bouton = QPushButton("Aller")
        self.page = Page()
        self.page.setStyleSheet("QTextBrowser { background: white; color: black; }")   # comme une vraie page
        self.etat = QLabel("")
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
        for w in (self.retour, self.recharger, self.methode, self.adresse, self.corps, self.keep_alive,
                  self.sans_cache, vider, bouton):
            barre.addWidget(w)
        separation = QSplitter()
        separation.addWidget(self.page)
        separation.addWidget(onglets)
        disposition = QVBoxLayout(self)
        disposition.addLayout(barre)
        disposition.addWidget(separation, 1)              # la page et les onglets prennent toute la hauteur
        disposition.addWidget(self.etat)

        bouton.clicked.connect(self.charger)
        vider.clicked.connect(self.vider_cache)
        self.adresse.returnPressed.connect(self.charger)
        self.corps.returnPressed.connect(self.charger)
        self.retour.clicked.connect(self.revenir)
        self.recharger.clicked.connect(self.recharger_page)
        self.page.setOpenLinks(False)
        self.page.anchorClicked.connect(self.clic_lien)

    # --- boîtes de dialogue appelées par le moteur
    def boite_identifiants(self, hote, zone):
        utilisateur, ok = QInputDialog.getText(self, "Authentification", f"{hote} — zone « {zone} »\nUtilisateur :")
        if not ok:
            return None
        mot_de_passe, ok = QInputDialog.getText(self, "Authentification", "Mot de passe :", QLineEdit.Password)
        return (utilisateur, mot_de_passe) if ok else None

    def boite_certificat(self, hote, raison):
        choix = QMessageBox.warning(self, "Certificat non fiable",
                                    f"Le certificat de {hote} n'est pas fiable :\n{raison}\n\nContinuer quand même ?",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        return choix == QMessageBox.Yes

    # --- actions de la barre
    def vider_cache(self):
        cache.clear()
        self.etapes.setPlainText("CACHE      : vidé (toutes les copies supprimées)")
        self.afficher_memoire()

    def charger(self):
        global KEEP_ALIVE, CACHE_ACTIF
        KEEP_ALIVE = self.keep_alive.isChecked()
        CACHE_ACTIF = not self.sans_cache.isChecked()
        methode = self.methode.currentText()
        corps = self.corps.text().encode() if methode == "POST" else None
        etapes = []
        try:
            url, rep = naviguer(methode, self.adresse.text(), corps, etapes)
            self.adresse.setText(url)
            self.afficher_page(url, methode, rep, etapes)
            separation = "\n" + "─" * 60 + "\n"
            self.requete.setPlainText(separation.join(montrer(r) for r in rep["toutes_requetes"]))
            self.reponse.setPlainText(separation.join(montrer(r) for r in rep["toutes_reponses"]))
            echanges = len(rep["toutes_reponses"])
            self.etat.setText(f"{rep['resume']}   ·   {len(rep['corps'])} octets   ·   {rep['duree'] * 1000:.0f} ms"
                              + (f"   ·   {echanges} échanges" if echanges > 1 else ""))
            if methode == "POST":
                self.methode.setCurrentText("GET")       # le POST est fait : la suite se fait en GET
        except Exception as erreur:
            etapes.append(f"ERREUR     : {erreur}")
            self.page.setHtml(f"<h2>Impossible d'afficher la page</h2><p>{html_lib.escape(str(erreur))}</p>")
            self.requete.setPlainText("(erreur : voir l'onglet Étapes)")
            self.reponse.setPlainText("(erreur : voir l'onglet Étapes)")
            self.etat.setText(f"Erreur : {erreur}")
        self.etapes.setPlainText("\n".join(etapes))
        self.afficher_memoire()

    def afficher_page(self, url, methode, rep, etapes):
        """Choisit comment afficher selon la méthode, le code et le Content-Type."""
        type_ = rep["en_tetes"].get("content-type", "")
        if rep["code"] == 204:
            etapes.append("AFFICHAGE  : 204 No Content → rien à afficher, on garde la page actuelle")
            return
        if not self.historique or self.historique[-1] != url:
            self.historique.append(url)
        Page.images = {}
        if methode == "HEAD":
            contenu = ("<h2>HEAD : seulement les en-têtes, pas de corps</h2><pre>"
                       + html_lib.escape(rep["reponse_brute"]) + "</pre>")
        elif type_.startswith("image/"):
            Page.images = {"image-recue": rep["corps"]}
            contenu = "<img src='image-recue'>"
        elif "html" in type_ or not type_:
            contenu = rep["corps"].decode(jeu_de_caracteres(rep["en_tetes"]), errors="replace")
            Page.images = charger_images(url, contenu, etapes) if "<img" in contenu.lower() else {}
        else:                                                  # texte brut, JSON… : affiché tel quel
            contenu = "<pre>" + html_lib.escape(apercu_corps(rep["en_tetes"], rep["corps"])) + "</pre>"
        self.page.setHtml(contenu)
        titre = re.search(r"<title>(.*?)</title>", contenu, re.I | re.S)
        self.setWindowTitle((html_lib.unescape(titre.group(1).strip()) + " — " if titre else "")
                            + "Navigateur HTTP/1.1 — version 2")

    def afficher_memoire(self):
        lignes = ["COOKIES"]
        for hote, liste in cookies.items():
            for nom, (valeur, secure) in liste.items():
                lignes.append(f"  {hote}  {nom}={valeur}" + ("  [Secure]" if secure else ""))
        lignes += ["", "CACHE"]
        for url, e in cache.items():
            reste = e["expire"] - time.time()
            lignes.append(f"  {url}  " + (f"frais encore {en_clair(reste)}" if reste > 0 else "à revalider")
                          + (f"  ETag {e['etag']}" if e["etag"] else ""))
        lignes += ["", "CONNEXIONS OUVERTES"] + [f"  {s}://{h}:{p}" for s, h, p in connexions]
        lignes += ["", "IDENTIFIANTS"] + [f"  {h}" for h in identifiants]
        lignes += ["", "CERTIFICATS ACCEPTÉS"] + [f"  {h}" for h in certificats_acceptes]
        self.memoire.setPlainText("\n".join(lignes))

    def recharger_page(self):
        global RECHARGER
        RECHARGER = True
        try:
            self.charger()
        finally:
            RECHARGER = False

    def clic_lien(self, lien):
        """Un lien garde la méthode choisie : POST sélectionné + clic sur /creer → vrai POST (201)."""
        texte = lien.toString()
        if texte.startswith("#"):                      # ancre dans la même page : pas de requête
            self.page.scrollToAnchor(texte[1:])
            return
        self.adresse.setText(url_absolue(self.adresse.text(), texte))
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
