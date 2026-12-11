"""Teste chaque fonction du navigateur v2 contre serveur.py (port 8000). Sans fenêtre.

Lancer :  python3 serveur.py   (dans un autre terminal)   puis   python3 tests/test_navigateur.py
"""
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import navigateur as nv

ok = ko = 0
def check(nom, cond, info=""):
    global ok, ko
    ok, ko = (ok + 1, ko) if cond else (ok, ko + 1)
    print(("  ✔ " if cond else "  ✘ ") + nom + ("" if cond else f"  {info}"))

def go(url, methode="GET", corps=None):
    e = []
    u, r = nv.naviguer(methode, url, corps, e)
    return u, r, e

def reset():
    for d in (nv.connexions, nv.cookies, nv.cache, nv.identifiants):
        d.clear()
    nv.certificats_acceptes.clear()

def erreur(fonction):
    try:
        fonction()
    except Exception as ex:
        return str(ex)
    return ""

B = "http://localhost:8000"

print("1. URL")
check("analyse complète", nv.analyser_url("http://localhost:8000/page?x=1#haut") == ("http", "localhost", 8000, "/page?x=1"))
check("sans http:// ni chemin", nv.analyser_url("localhost:8000") == ("http", "localhost", 8000, "/"))
check("question sans chemin", nv.analyser_url("localhost:8000?x=1")[3] == "/?x=1")
check("https → port 443", nv.analyser_url("HTTPS://Example.com")[:3] == ("https", "example.com", 443))
check("IPv6 [::1]:8000", nv.analyser_url("http://[::1]:8000/a")[1:3] == ("::1", 8000))
check("espaces et accents encodés", nv.analyser_url("localhost/mon café")[3] == "/mon%20caf%C3%A9")
check("schéma inconnu refusé", "non supporté" in erreur(lambda: nv.analyser_url("ftp://x/")))
base = "http://localhost:8000/dossier/page.html?x=1"
for lien, attendu in (("/a", "http://localhost:8000/a"), ("b.html", "http://localhost:8000/dossier/b.html"),
                      ("../c", "http://localhost:8000/c"), ("?q=2", "http://localhost:8000/dossier/page.html?q=2"),
                      ("//autre.com/x", "http://autre.com/x"), ("https://x.org/", "https://x.org/")):
    check(f"lien « {lien} »", nv.url_absolue(base, lien) == attendu, nv.url_absolue(base, lien))
check("port par défaut pas écrit", nv.url_absolue("http://example.com/a", "/b") == "http://example.com/b")

print("2-4. Connexion, requête, réponse")
reset()
u, r, e = go(B + "/")
check("accueil = liste des pages", r["code"] == 200 and r["corps"].count(b"<li>") >= 20)
check("Host + Connection dans la requête", "Host: localhost:8000\r\n" in r["requete"] and "Connection: keep-alive" in r["requete"])
check("onglet Réponse montre aussi le corps", "<li>" in r["reponse_brute"])
u, r, e = go(B + "/images")
imgs = nv.charger_images(u, r["corps"].decode(), e)
check("3 images téléchargées", len(imgs) == 3 and all(v.startswith(b"\x89PNG") for v in imgs.values()))
check("Keep-Alive : les 3 images réutilisent la connexion", sum("réutilise" in x for x in e) >= 3, e)
imgs = nv.charger_images(u, "<img src='/nexiste.png'><img src=http://nexiste.invalid/x.png>", e)
check("image cassée → la page continue", "/nexiste.png" in imgs and any("IMAGE      : échec" in x for x in e))
nv.KEEP_ALIVE = False; reset()
u, r, e = go(B + "/images"); nv.charger_images(u, r["corps"].decode(), e)
check("sans Keep-Alive : 4 connexions TCP", sum(x.startswith("TCP        : connecté") for x in e) == 4)
check("sans Keep-Alive : Connection: close envoyé", "Connection: close" in r["requete"])
nv.KEEP_ALIVE = True; reset()
u, r, e = go(B + "/img/rouge.png"); check("image seule : image/png", r["en_tetes"]["content-type"] == "image/png"
                                         and "[" in r["reponse_brute"] and "octets binaires" in r["reponse_brute"])
u, r, e = go(B + "/texte"); check("texte brut : text/plain", r["en_tetes"]["content-type"].startswith("text/plain"))
u, r, e = go(B + "/accents"); check("UTF-8 : accents corrects", "Café" in r["corps"].decode(nv.jeu_de_caracteres(r["en_tetes"])))

print("8. Redirections, méthodes, codes")
u, r, e = go(B + "/redirection")
check("302 suivie", u.endswith("/page1.html") and r["code"] == 200 and any("REDIRECTION: 302" in x for x in e))
u, r, e = go(B + "/ancienne-page"); check("301 suivie", u.endswith("/page2.html") and r["code"] == 200)
check("boucle détectée", "boucle" in erreur(lambda: go(B + "/boucle")))
u, r, e = go(B + "/creer", "POST", b"nom=olive&prix=20")
check("POST → 201 + Location", r["code"] == 201 and "location" in r["en_tetes"] and "Content-Length: 17" in r["requete"])
u, r, e = go(B + "/creer", "POST", b"")
check("POST vide → Content-Length: 0", r["code"] == 201 and "Content-Length: 0" in r["requete"])
u, r, e = go(B + "/creer", "POST", b"<script>alert(1)</script>")
check("le serveur échappe ce qu'on envoie", b"&lt;script&gt;" in r["corps"])
u, r, e = go(B + "/formulaire", "POST", b"a=1")
check("POST → 303 → GET /merci", u.endswith("/merci") and r["code"] == 200)
check("POST → 303 → GET : les 2 réponses gardées", [x[:12] for x in r["toutes_reponses"]] == ["HTTP/1.1 303", "HTTP/1.1 200"])
u, r, e = go(B + "/entetes", "HEAD"); check("HEAD sans corps", r["code"] == 200 and r["corps"] == b"")
go(B + "/chunked", "HEAD"); u, r, e = go(B + "/page1.html")
check("HEAD /chunked puis GET sur la même connexion", r["code"] == 200 and b"Page 1" in r["corps"])
u, r, e = go(B + "/vide"); check("204 No Content", r["code"] == 204)
for c, s in (("/interdit", 403), ("/nexiste-pas", 404), ("/nimporte/quoi.html", 404), ("/erreur", 500)):
    check(f"{c} → {s}", go(B + c)[1]["code"] == s)
u, r, e = go(B + "/chunked")
check("chunked recollé", b"morceau" in r["corps"] and r["corps"].endswith(b"</html>") and any("morceaux" in x for x in e))
u, r, e = go(B + "/gzip"); check("gzip décompressé", b"<html" in r["corps"].lower() and any("GZIP" in x for x in e))
u, r, e = go(B + "/sans-longueur"); check("corps lu jusqu'à la fermeture", r["code"] == 200 and b"</html>" in r["corps"]
                                          and any("fermée" in x for x in e))
u, r, e = go(B + "/fermer"); check("Connection: close → fermée", any("fermée" in x for x in e) and not nv.connexions)
u, r, e = go(B + "/dossier/sous-page"); check("sous-dossier", r["code"] == 200)
check("lien ../page2.html résolu", nv.url_absolue(u, "../page2.html") == B + "/page2.html")

print("5. Cookies")
go(B + "/cookie")
check("3 cookies reçus", len(nv.cookies["localhost"]) == 3)
u, r, e = go(B + "/cookie/voir")
check("cookie Secure pas envoyé en http", "session=abc123" in r["requete"]
      and "jeton" not in r["requete"].split("Cookie:")[1].split("\r\n")[0])
go(B + "/cookie/supprimer"); check("Max-Age=0 supprime", set(nv.cookies["localhost"]) == {"jeton"})
nv.recevoir_cookies("localhost", ["jeton=; Expires=Thu, 01 Jan 1970 00:00:00 GMT"], [])
check("Expires dans le passé supprime", "jeton" not in nv.cookies["localhost"])

print("6. Cache")
reset()
go(B + "/cache"); u, r, e = go(B + "/cache")
check("cache frais → aucune requête", any("AUCUNE requête" in x for x in e) and r["code"] == 200)
check("cache gardé 20 jours", nv.cache[B + "/cache"]["expire"] - time.time() > 19 * 86400)
nv.RECHARGER = True; u, r, e = go(B + "/cache"); nv.RECHARGER = False
check("↻ recharger une copie fraîche → 304", any("304 Not" in x for x in e) and r["corps"])
nv.cache[B + "/cache"]["expire"] = 0
u, r, e = go(B + "/cache"); check("expiré → 304 → copie", any("304" in x for x in e) and r["code"] == 200 and r["corps"])
go(B + "/revalider"); u, r, e = go(B + "/revalider"); check("Last-Modified → 304", any("304 Not" in x for x in e))
for chemin in ("/", "/page1.html", "/images", "/gzip", "/merci"):
    go(B + chemin); u, r, e = go(B + chemin)
    check(f"{chemin} : 2e visite → 304", any("304 Not" in x for x in e) and r["code"] == 200 and r["corps"])
go(B + "/no-store"); check("no-store pas en cache", B + "/no-store" not in nv.cache)
nv.CACHE_ACTIF = False
u, r, e = go(B + "/cache")
check("cache désactivé → vraie requête 200", r["code"] == 200 and "Cache-Control: no-cache" in r["requete"]
      and not any("AUCUNE requête" in x for x in e))
nv.CACHE_ACTIF = True

print("7-8. Authentification")
nv.demander_identifiants = lambda h, z: None
u, r, e = go(B + "/prive"); check("401 → annulé → page 401", r["code"] == 401)
nv.demander_identifiants = lambda h, z: ("isims", "isims2026")
u, r, e = go(B + "/prive"); check("401 → login → 200", r["code"] == 200 and any("Basic aXNpbXM6aXNpbXMyMDI2" in x for x in e))
u, r, e = go(B + "/prive/autre"); check("Authorization envoyé d'office", r["code"] == 200 and "Authorization" in r["requete"])
nv.identifiants.clear(); nv.demander_identifiants = lambda h, z: ("isims", "faux")
u, r, e = go(B + "/prive"); check("mauvais mot de passe 3 fois → 401", r["code"] == 401 and not nv.identifiants
                                   and sum("refusés" in x for x in e) == 3)
reponses = iter([("isims", "faux"), ("isims", "isims2026")])
nv.identifiants.clear(); nv.demander_identifiants = lambda h, z: next(reponses)
u, r, e = go(B + "/prive"); check("faux puis bon mot de passe → redemandé → 200", r["code"] == 200)

print("2. HTTPS et erreurs réseau")
reset(); nv.accepter_certificat = lambda h, raison: False
check("certificat auto-signé refusé", "non fiable" in erreur(lambda: go("https://localhost:8443/")))
nv.accepter_certificat = lambda h, raison: True
u, r, e = go("https://localhost:8443/")
check("certificat accepté → HTTPS 200", r["code"] == 200 and any("TLS        : TLS" in x for x in e))
go("https://localhost:8443/cookie"); u, r, e = go("https://localhost:8443/cookie/voir")
check("cookie Secure envoyé en https", "jeton=XYZ" in r["requete"])
check("erreur DNS", erreur(lambda: go("http://nexiste.invalid/")) != "")
check("serveur arrêté → message clair", "impossible de se connecter" in erreur(lambda: go("http://localhost:8999/")))

print("Keep-Alive : connexion fermée par le serveur (15 s d'inactivité)")
reset(); go(B + "/page1.html"); time.sleep(16)
u, r, e = go(B + "/page1.html")
check("connexion morte → réessai sur une nouvelle", r["code"] == 200 and any("on en ouvre une nouvelle" in x for x in e), e)

print(f"\n{ok} OK, {ko} échec(s)"); sys.exit(1 if ko else 0)
