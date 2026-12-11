"""Teste la FENÊTRE du navigateur (clics, retour, recharger, boîtes de dialogue…) sans l'afficher.

Lancer :  python3 serveur.py   (dans un autre terminal)   puis
          QT_QPA_PLATFORM=offscreen python3 tests/test_fenetre.py
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox
from PySide6.QtCore import QUrl
import navigateur as n
app = QApplication([])
f = n.Navigateur(); f.resize(1300, 800); f.show(); app.processEvents()
reponses = iter([("isims", True), ("isims2026", True)])
QInputDialog.getText = staticmethod(lambda *a, **k: next(reponses))
QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.Yes)
ok = ko = 0
def check(nom, cond, info=""):
    global ok, ko
    ok, ko = (ok + 1, ko) if cond else (ok, ko + 1)
    print(("  ✔ " if cond else "  ✘ ") + nom + ("" if cond else f"   {info}"))
def aller(u, m="GET", c=""):
    f.methode.setCurrentText(m); f.corps.setText(c); f.adresse.setText(u); f.charger(); app.processEvents()
def snap(nom): pass
B = "http://localhost:8000"
aller(B + "/"); snap("01-accueil")
check("accueil affiché + état", "Pages du serveur" in f.page.toPlainText() and "200 OK" in f.etat.text())
check("titre de fenêtre = <title>", f.windowTitle().startswith("Pages du serveur"))
f.clic_lien(QUrl("/images")); app.processEvents(); snap("02-images")
check("clic lien → /images", f.adresse.text() == B + "/images" and len(n.Page.images) == 3)
f.revenir(); app.processEvents()
check("◀ retour → accueil", f.adresse.text() == B + "/" and "Pages du serveur" in f.page.toPlainText())
aller(B + "/liens"); f.clic_lien(QUrl("#bas")); app.processEvents()
check("#ancre : pas de requête, on reste", f.adresse.text() == B + "/liens" and f.page.verticalScrollBar().value() > 0)
f.clic_lien(QUrl("dossier/sous-page")); f.clic_lien(QUrl("../page2.html")); app.processEvents()
check("liens relatifs + ../", f.adresse.text() == B + "/page2.html" and "Page 2" in f.page.toPlainText())
aller(B + "/creer", "POST", "nom=olive"); snap("03-post-201")
check("POST → 201", "201 Created" in f.etat.text() and "olive" in f.page.toPlainText())
check("après POST la méthode revient à GET", f.methode.currentText() == "GET")
aller(B + "/"); f.methode.setCurrentText("POST"); f.corps.setText("x=1"); f.clic_lien(QUrl("/creer")); app.processEvents()
check("POST + clic lien → 201", "201" in f.etat.text())
aller(B + "/formulaire", "POST", "a=1"); snap("04-post-303")
check("303 : les 2 réponses dans l'onglet", "303 See Other" in f.reponse.toPlainText() and "200 OK" in f.reponse.toPlainText())
aller(B + "/page1.html"); avant = f.page.toPlainText(); aller(B + "/vide")
check("204 → on garde la page", f.page.toPlainText() == avant and "204" in f.etat.text())
aller(B + "/entetes", "HEAD"); snap("05-head")
check("HEAD : en-têtes affichés", "HEAD" in f.page.toPlainText() and "Content-Type" in f.page.toPlainText())
aller(B + "/img/rouge.png"); check("image seule affichée", "image-recue" in n.Page.images)
aller(B + "/texte"); check("texte brut affiché tel quel", "<b> reste <b>" in f.page.toPlainText())
aller(B + "/accents"); check("accents", "Café" in f.page.toPlainText())
for c, s in (("/bonjour", "404"), ("/interdit", "403"), ("/erreur", "500")):
    aller(B + c); check(f"{c} → {s}", s in f.etat.text())
aller(B + "/bonjour"); snap("06-404")
aller(B + "/prive"); snap("07-prive")
check("401 → login → zone privée", "Zone privée" in f.page.toPlainText() and "401" in f.reponse.toPlainText())
aller(B + "/cookie"); aller(B + "/cookie/voir"); snap("08-cookies")
check("cookies envoyés", "session=abc123" in f.page.toPlainText() and "session=abc123" in f.memoire.toPlainText())
aller(B + "/cache"); aller(B + "/cache"); snap("09-cache")
check("cache : copie sans requête", "rien reçu" in f.reponse.toPlainText() and "aucune requête" in f.etat.text())
f.adresse.setText(B + "/cache"); f.recharger_page(); app.processEvents(); snap("10-recharger-304")
check("↻ → 304", "304 Not Modified" in f.reponse.toPlainText() and "304" in f.etat.text())
aller(B + "/page1.html"); aller(B + "/page1.html"); check("2e visite page1 → 304", "304" in f.reponse.toPlainText())
f.sans_cache.setChecked(True); aller(B + "/page1.html")
check("Désactiver le cache → 200", "200 OK" in f.reponse.toPlainText() and "no-cache" in f.requete.toPlainText())
f.sans_cache.setChecked(False)
aller(B + "/chunked"); snap("11-chunked"); check("chunked", "morceaux" in f.etapes.toPlainText())
aller(B + "/gzip"); f.sans_cache.setChecked(True); aller(B + "/gzip"); f.sans_cache.setChecked(False)
check("gzip", "GZIP" in f.etapes.toPlainText())
f.keep_alive.setChecked(False); f.vider_cache(); aller(B + "/images"); snap("12-sans-keep-alive")
check("sans Keep-Alive : plusieurs TCP", f.etapes.toPlainText().count("TCP        : connecté") == 4)
f.keep_alive.setChecked(True)
aller("https://localhost:8443/"); snap("13-https")
check("HTTPS accepté", "Pages du serveur" in f.page.toPlainText() and "TLS        : TLS" in f.etapes.toPlainText())
aller(B + "/boucle"); check("boucle → message", "boucle" in f.page.toPlainText())
aller("http://localhost:8999/"); snap("14-serveur-arrete"); check("serveur arrêté → message", "impossible" in f.page.toPlainText())
aller("ftp://x/"); check("schéma inconnu → message", "non supporté" in f.page.toPlainText())
aller(B + "/"); f.adresse.setText(B + "/page1.html"); f.adresse.returnPressed.emit(); app.processEvents()
check("Entrée dans la barre", "Page 1" in f.page.toPlainText())
print(f"\n{ok} OK, {ko} échec(s)"); sys.exit(1 if ko else 0)
