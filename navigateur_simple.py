"""Navigateur HTTP/1.1 — version la plus simple possible (un seul fichier).

Idée : on ouvre une socket TCP, on écrit la requête HTTP à la main (du texte),
on lit la réponse, et on AFFICHE tout : les étapes, la requête brute, la réponse brute, la page.

Aucune bibliothèque HTTP n'est utilisée (pas de requests, urllib, http.client).
Seulement : socket (réseau), ssl (pour https) et PySide6 (la fenêtre).

Lancer :  python3 navigateur_simple.py
"""

import socket
import ssl
import sys

from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLineEdit, QPlainTextEdit, QPushButton,
                               QSplitter, QTabWidget, QTextBrowser, QVBoxLayout, QWidget)


# ============================================================ 1. analyser l'URL
def analyser_url(url):
    """'http://localhost:8000/page.html' → ('http', 'localhost', 8000, '/page.html')"""
    if "://" not in url:
        url = "http://" + url
    schema, reste = url.split("://", 1)              # 'http' et 'localhost:8000/page.html'
    if "/" in reste:
        hote_port, chemin = reste.split("/", 1)      # 'localhost:8000' et 'page.html'
        chemin = "/" + chemin
    else:
        hote_port, chemin = reste, "/"
    if ":" in hote_port:
        hote, port = hote_port.split(":")
        port = int(port)
    else:
        hote = hote_port
        port = 443 if schema == "https" else 80      # ports par défaut
    return schema, hote, port, chemin


# ============================================================ 2. le cœur : une requête HTTP
def requete_http(url, etapes):
    """Envoie GET et renvoie (ligne_statut, en_tetes, corps, requete_brute, reponse_brute).
    Chaque étape est ajoutée à la liste 'etapes' pour être affichée."""
    schema, hote, port, chemin = analyser_url(url)
    etapes.append(f"1. URL      : schéma={schema}  hôte={hote}  port={port}  chemin={chemin}")

    # DNS : nom → adresse IP
    ip = socket.gethostbyname(hote)
    etapes.append(f"2. DNS      : {hote} → {ip}")

    # TCP : connexion (poignée de main SYN / SYN-ACK / ACK faite par le système)
    sock = socket.create_connection((ip, port), timeout=10)
    etapes.append(f"3. TCP      : connecté à {ip}:{port}")

    # TLS : seulement pour https (chiffrement)
    if schema == "https":
        sock = ssl.create_default_context().wrap_socket(sock, server_hostname=hote)
        etapes.append(f"4. TLS      : connexion chiffrée ({sock.version()})")
    else:
        etapes.append("4. TLS      : aucun (http = non chiffré)")

    # La requête HTTP/1.1 est du TEXTE. Chaque ligne finit par \r\n, une ligne vide termine les en-têtes.
    requete = (f"GET {chemin} HTTP/1.1\r\n"
               f"Host: {hote}\r\n"                   # obligatoire en HTTP/1.1
               f"User-Agent: NavigateurSimple/1.0\r\n"
               f"Connection: close\r\n"              # le serveur fermera la connexion après la réponse
               f"\r\n")
    sock.sendall(requete.encode())
    etapes.append(f"5. ENVOI    : {len(requete)} octets envoyés (voir l'onglet Requête)")

    # On lit TOUT jusqu'à ce que le serveur ferme la connexion (grâce à Connection: close)
    reponse = b""
    while True:
        morceau = sock.recv(4096)
        if not morceau:                              # b"" = connexion fermée → fin de la réponse
            break
        reponse += morceau
    sock.close()
    etapes.append(f"6. RÉCEPTION: {len(reponse)} octets reçus, connexion fermée par le serveur")

    # La réponse = en-têtes + ligne vide + corps
    entete_brut, _, corps = reponse.partition(b"\r\n\r\n")
    lignes = entete_brut.decode("latin-1").split("\r\n")
    ligne_statut = lignes[0]                         # ex. 'HTTP/1.1 200 OK'
    en_tetes = {}
    for ligne in lignes[1:]:
        nom, _, valeur = ligne.partition(":")
        en_tetes[nom.strip().lower()] = valeur.strip()
    etapes.append(f"7. STATUT   : {ligne_statut}")

    # Si le serveur envoie le corps en morceaux (chunked), on les recolle
    if en_tetes.get("transfer-encoding") == "chunked":
        corps = decoder_chunked(corps)
        etapes.append("8. CORPS    : Transfer-Encoding: chunked → morceaux recollés")
    else:
        etapes.append(f"8. CORPS    : {len(corps)} octets")

    return ligne_statut, en_tetes, corps, requete, entete_brut.decode("latin-1")


def decoder_chunked(donnees):
    """Format chunked : <taille en hexadécimal>\r\n<données>\r\n ... 0\r\n\r\n"""
    corps = b""
    while True:
        taille_hex, _, donnees = donnees.partition(b"\r\n")
        taille = int(taille_hex, 16)
        if taille == 0:
            return corps
        corps += donnees[:taille]
        donnees = donnees[taille + 2:]               # +2 pour sauter le \r\n après les données


# ============================================================ 3. naviguer (avec redirections)
def naviguer(url, etapes):
    """Suit jusqu'à 5 redirections (301, 302, 303, 307, 308) grâce à l'en-tête Location."""
    for _ in range(5):
        etapes.append(f"──────── GET {url}")
        resultat = requete_http(url, etapes)
        ligne_statut, en_tetes = resultat[0], resultat[1]
        code = int(ligne_statut.split()[1])
        if code in (301, 302, 303, 307, 308) and "location" in en_tetes:
            nouvelle = en_tetes["location"]
            if nouvelle.startswith("/"):             # adresse relative → on garde le même serveur
                schema, hote, port, _ = analyser_url(url)
                nouvelle = f"{schema}://{hote}:{port}{nouvelle}"
            etapes.append(f"   REDIRECTION {code} → {nouvelle}")
            url = nouvelle
            continue
        return url, resultat
    raise Exception("Trop de redirections")


# ============================================================ 4. la fenêtre
class Navigateur(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Navigateur HTTP/1.1 — version simple")
        self.resize(1300, 800)

        self.adresse = QLineEdit("http://localhost:8000/")
        bouton = QPushButton("Aller")
        self.page = QTextBrowser()                   # la page HTML affichée
        self.etapes = QPlainTextEdit()               # ce que fait le navigateur
        self.requete = QPlainTextEdit()              # le texte envoyé
        self.reponse = QPlainTextEdit()              # le texte reçu (en-têtes)
        for zone in (self.etapes, self.requete, self.reponse):
            zone.setReadOnly(True)
            zone.setStyleSheet("font-family: Menlo, Consolas, monospace; font-size: 13px;")

        onglets = QTabWidget()
        onglets.addTab(self.etapes, "Étapes")
        onglets.addTab(self.requete, "Requête envoyée")
        onglets.addTab(self.reponse, "Réponse reçue")

        barre = QHBoxLayout()
        barre.addWidget(self.adresse)
        barre.addWidget(bouton)
        separation = QSplitter()
        separation.addWidget(self.page)
        separation.addWidget(onglets)
        disposition = QVBoxLayout(self)
        disposition.addLayout(barre)
        disposition.addWidget(separation)

        bouton.clicked.connect(self.charger)
        self.adresse.returnPressed.connect(self.charger)
        self.page.setOpenLinks(False)
        self.page.anchorClicked.connect(self.clic_lien)

    def charger(self):
        etapes = []
        try:
            url, (ligne_statut, en_tetes, corps, requete, reponse) = naviguer(self.adresse.text(), etapes)
            self.adresse.setText(url)
            self.page.setHtml(corps.decode("utf-8", errors="replace"))
            self.requete.setPlainText(requete.replace("\r\n", "\\r\\n\n"))   # on montre les \r\n
            self.reponse.setPlainText(reponse.replace("\r\n", "\\r\\n\n"))
        except Exception as erreur:
            etapes.append(f"ERREUR : {erreur}")
            self.page.setHtml(f"<h2>Impossible d'afficher la page</h2><p>{erreur}</p>")
        self.etapes.setPlainText("\n".join(etapes))

    def clic_lien(self, lien):
        lien = lien.toString()
        if lien.startswith("/"):
            schema, hote, port, _ = analyser_url(self.adresse.text())
            lien = f"{schema}://{hote}:{port}{lien}"
        self.adresse.setText(lien)
        self.charger()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    fenetre = Navigateur()
    fenetre.show()
    fenetre.charger()
    sys.exit(app.exec())
