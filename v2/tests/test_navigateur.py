"""Teste chaque fonction du navigateur v2 contre le serveur de démo (port 8080). Sans fenêtre."""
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

B = "http://localhost:8080"
reset()
u, r, e = go(B + "/")
check("200 + page", r["code"] == 200 and b"Serveur" in r["corps"])
imgs = nv.charger_images(u, r["corps"].decode(), e)
check("3 images téléchargées", len(imgs) == 3 and all(v.startswith(b"\x89PNG") for v in imgs.values()))
check("Keep-Alive : connexion réutilisée", sum("réutilise" in x for x in e) == 3, e)
nv.KEEP_ALIVE = False; reset()
u, r, e = go(B + "/"); nv.charger_images(u, r["corps"].decode(), e)
check("sans Keep-Alive : 4 connexions TCP", sum(x.startswith("TCP        : connecté") for x in e) == 4)
nv.KEEP_ALIVE = True; reset()
u, r, e = go(B + "/redirection")
check("302 suivie", u.endswith("/cible") and r["code"] == 200 and any("REDIRECTION: 302" in x for x in e))
u, r, e = go(B + "/chaine"); check("3 redirections", sum("REDIRECTION" in x for x in e) == 3 and r["code"] == 200)
try:
    go(B + "/boucle"); check("boucle détectée", False)
except Exception as ex:
    check("boucle détectée", "redirections" in str(ex))
u, r, e = go(B + "/creer", "POST", b"nom=olive&prix=20")
check("POST → 201 + Location", r["code"] == 201 and "location" in r["en_tetes"] and "Content-Length: 17" in r["requete"])
u, r, e = go(B + "/formulaire", "POST", b"a=1")
check("POST → 303 → GET /merci", u.endswith("/merci") and r["code"] == 200)
u, r, e = go(B + "/entetes", "HEAD"); check("HEAD sans corps", r["code"] == 200 and r["corps"] == b"")
u, r, e = go(B + "/vide"); check("204", r["code"] == 204)
for c, s in (("/interdit", 403), ("/nexiste-pas", 404), ("/erreur", 500)):
    check(str(s), go(B + c)[1]["code"] == s)
u, r, e = go(B + "/chunked"); check("chunked recollé", b"Morceau" in r["corps"] and any("morceaux" in x for x in e))
u, r, e = go(B + "/gzip"); check("gzip décompressé", b"<html" in r["corps"].lower() and any("GZIP" in x for x in e))
u, r, e = go(B + "/sans-longueur"); check("corps lu jusqu'à la fermeture", r["code"] == 200 and b"</html>" in r["corps"])
u, r, e = go(B + "/fermer"); check("Connection: close → fermée", any("fermée" in x for x in e) and not nv.connexions)
go(B + "/cookie")
check("3 cookies reçus", len(nv.cookies["localhost"]) == 3)
u, r, e = go(B + "/cookie/voir")
check("cookie Secure pas envoyé en http", "session=abc123" in r["requete"] and "jeton" not in r["requete"].split("Cookie:")[1].split("\r\n")[0])
go(B + "/cookie/supprimer"); check("Max-Age=0 supprime", set(nv.cookies["localhost"]) == {"jeton"})
reset()
go(B + "/cache"); u, r, e = go(B + "/cache")
check("cache frais → aucune requête", any("AUCUNE requête" in x for x in e) and r["code"] == 200)
nv.cache[B + "/cache"]["expire"] = 0
u, r, e = go(B + "/cache"); check("expiré → 304 → copie", any("304" in x for x in e) and r["code"] == 200 and r["corps"])
go(B + "/revalider"); u, r, e = go(B + "/revalider"); check("no-cache → toujours 304", any("304 Not" in x for x in e))
go(B + "/no-store"); check("no-store pas en cache", B + "/no-store" not in nv.cache)
nv.demander_identifiants = lambda h, z: None
u, r, e = go(B + "/prive/"); check("401 sans login", r["code"] == 401)
nv.demander_identifiants = lambda h, z: ("isims", "isims2026")
u, r, e = go(B + "/prive/"); check("401 → login → 200", r["code"] == 200 and any("Basic aXNpbXM6aXNpbXMyMDI2" in x for x in e))
u, r, e = go(B + "/prive/secret.html"); check("Authorization envoyé d'office", r["code"] == 200)
nv.identifiants.clear(); nv.demander_identifiants = lambda h, z: ("isims", "faux")
u, r, e = go(B + "/prive/"); check("mauvais mot de passe → 401", r["code"] == 401 and not nv.identifiants)
try:
    go("https://localhost:8443/"); check("certificat auto-signé refusé", False)
except Exception as ex:
    check("certificat auto-signé refusé", "CERTIFICATE_VERIFY_FAILED" in str(ex), ex)
try:
    go("http://nexiste.invalid/"); check("erreur DNS", False)
except Exception as ex:
    check("erreur DNS", True)
# connexion Keep-Alive fermée par le serveur (timeout 15 s) → nouvelle connexion
reset(); go(B + "/cible"); time.sleep(16)
u, r, e = go(B + "/cible"); check("connexion morte → réessai", r["code"] == 200 and any("nouvelle connexion" in x for x in e), e)
print(f"\n{ok} OK, {ko} échec(s)"); sys.exit(1 if ko else 0)
