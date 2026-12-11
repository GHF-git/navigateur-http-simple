# Navigateur HTTP/1.1 — version 2

Un navigateur web écrit **sans bibliothèque HTTP** : seulement `socket` (TCP), `ssl` (TLS) et `zlib` (gzip)
de Python, et PySide6 pour la fenêtre. Toute la « cuisine interne » de HTTP/1.1 est visible : chaque étape,
la requête envoyée octet par octet, la réponse reçue, les cookies, le cache et les connexions ouvertes.

Projet du cours **Administration et sécurité des serveurs web** — ISIMS, D-IINFO, TD1 :
**Ghassen Frikha** et **Ayoub Ben Hamed**.

| Fichier | Rôle |
|---|---|
| `navigateur.py` | le navigateur (un seul fichier, 9 parties numérotées) |
| `serveur.py` | serveur de test : l'accueil liste toutes les pages ; une adresse inconnue → 404 |
| `tests/test_navigateur.py` | 73 vérifications du moteur (sans fenêtre) |
| `tests/test_fenetre.py` | 32 vérifications de la fenêtre (clics, retour, boîtes de dialogue…) |
| `expose/` | l'exposé PowerPoint |
| `videos/` | le navigateur utilisé dans chaque situation (sans texte ni commentaire) |

## Installation (une seule fois)

Il faut **Python 3.10 ou plus récent** et `git`.

```bash
git clone https://github.com/GHF-git/navigateur-http-simple.git
cd navigateur-http-simple/v2
python3 -m venv .venv
source .venv/bin/activate          # Windows : .venv\Scripts\activate
pip install PySide6
```

`openssl` (déjà présent sur macOS et Linux) sert à créer le certificat HTTPS de test au premier lancement du
serveur. Sans lui, le serveur marche quand même, en http seulement.

## Lancer

Deux terminaux, dans le dossier `v2`, avec le `.venv` activé :

```bash
python3 serveur.py        # terminal 1 : http://localhost:8000/  et  https://localhost:8443/
python3 navigateur.py     # terminal 2 : la fenêtre s'ouvre sur http://localhost:8000/
```

Arrêter : `Ctrl+C` dans le terminal du serveur, fermer la fenêtre du navigateur.

Tests automatiques (serveur lancé) :

```bash
python3 tests/test_navigateur.py                            # → 73 OK, 0 échec(s)  (attend 16 s à la fin : normal)
QT_QPA_PLATFORM=offscreen python3 tests/test_fenetre.py     # → 32 OK, 0 échec(s)  (Windows : sans QT_QPA_PLATFORM)
```

## La fenêtre

```
[◀] [↻] [GET▾] [ adresse ] [ corps du POST ] ☑ Keep-Alive  ☐ Désactiver le cache  [Vider le cache] [Aller]
┌──────────── page ────────────┐┌ Étapes | Requête envoyée | Réponse reçue | Cookies et cache ┐
└──────────────────────────────┘└──────────────────────────────────────────────────────────────┘
HTTP/1.1 200 OK · 1966 octets · 12 ms · 2 échanges
```

| Élément | Rôle |
|---|---|
| ◀ | page précédente (historique) |
| ↻ | recharger en demandant au serveur si la page a changé (→ 304 si non) |
| GET / HEAD / POST | méthode de la requête ; après un POST, elle revient à GET |
| corps du POST | les données envoyées avec POST (ex. `nom=olive&prix=20`) |
| Keep-Alive | coché : une connexion TCP réutilisée ; décoché : une connexion par requête |
| Désactiver le cache | le cache est ignoré, chaque requête part au serveur |
| Vider le cache | efface toutes les copies gardées |
| Étapes | URL, DNS, TCP, TLS, envoi, statut, corps, cookies, cache, redirections, login… |
| Requête envoyée / Réponse reçue | le texte brut échangé, `\r\n` visibles ; tous les échanges d'une redirection |
| Cookies et cache | ce que le navigateur garde en mémoire, et les connexions ouvertes |
| barre du bas | ce que le serveur a vraiment répondu (ex. `304 Not Modified → copie du cache affichée`), taille, durée, nombre d'échanges |

## Les pages du serveur de test

| Adresse | Ce qu'elle montre |
|---|---|
| `/` | la liste de toutes les pages |
| `/page1.html`, `/page2.html` | page simple (2e visite → 304) |
| `/images` | 3 images téléchargées sur la même connexion (Keep-Alive) |
| `/img/rouge.png` | une image seule (`Content-Type: image/png`) |
| `/texte` | texte brut (`text/plain`) : le HTML n'est pas interprété |
| `/liens` | liens relatifs, `../`, `?question`, `#ancre` (sans requête) |
| `/accents` | page UTF-8 (é, ç, €, arabe) |
| `/redirection`, `/ancienne-page` | 302 et 301 suivies automatiquement |
| `/boucle` | redirection infinie → détectée |
| `/formulaire` | POST → 303 → GET `/merci` |
| `/creer` | POST → 201 Created + `Location` |
| `/vide` | 204 No Content : la page actuelle reste affichée |
| `/prive` | 401 → boîte de connexion (`isims` / `isims2026`) |
| `/interdit`, `/erreur` | 403, 500 |
| `/cookie`, `/cookie/voir`, `/cookie/supprimer` | dépôt de 3 cookies (dont un `Secure`), envoi, suppression |
| `/cache` | gardée 20 jours : 2e visite sans aucune requête ; ↻ → 304 |
| `/revalider` | `Last-Modified` + `no-cache` → 304 |
| `/no-store` | jamais mise en cache |
| `/chunked`, `/gzip` | corps en morceaux, corps compressé |
| `/fermer`, `/sans-longueur` | `Connection: close` ; corps lu jusqu'à la fermeture |
| `/entetes` | les en-têtes reçus par le serveur (à essayer aussi en HEAD) |
| n'importe quoi d'autre | **404 Page introuvable** |

En https (`https://localhost:8443/`), le certificat est auto-signé : le navigateur le **refuse** et demande
s'il faut continuer quand même, comme un vrai navigateur.

---

## Comment marche le code

Le trajet d'un clic sur « Aller » :

```
charger()                                   ← 9. la fenêtre lit l'adresse, la méthode, le corps
 └─ naviguer()                              ← 8. boucle : redirections 3xx et 401
     └─ requete_http()                      ← 7. UNE requête complète
         ├─ analyser_url()                  ← 1. découpe l'adresse
         ├─ cache / cookies / identifiants  ← 6, 5, 8. ce qu'il faut ajouter à la requête
         ├─ construire_requete()            ← 3. le texte HTTP
         ├─ obtenir_connexion()             ← 2. DNS, TCP, TLS (ou connexion réutilisée)
         ├─ lire_reponse()                  ← 4. statut, en-têtes, corps
         └─ recevoir_cookies() / mettre_en_cache()
 └─ afficher_page()                         ← 9. HTML (+ charger_images), image, texte, HEAD, 204
```

Les **mémoires** du navigateur, en haut du fichier, durent d'une page à l'autre : `connexions`,
`cookies`, `cache`, `identifiants`, `certificats_acceptes`.

### 1. URL — `analyser_url()`, `url_absolue()`
`http://localhost:8000/page?x=1#haut` → schéma `http`, hôte `localhost`, port `8000` (80 ou 443 par défaut),
chemin `/page?x=1`. Le `#fragment` n'est jamais envoyé. Les espaces et accents sont encodés (`%20`, `%C3%A9`).
Les adresses IPv6 s'écrivent `[::1]:8000`. `url_absolue()` transforme un lien de la page (`/a`, `b.html`,
`../c`, `?q=1`, `//hote/x`) en adresse complète : utilisé pour les liens, les `Location:` et les images.

### 2. Connexion — `obtenir_connexion()`, `fermer_connexion()`
- **Keep-Alive** : une socket déjà ouverte vers ce (schéma, hôte, port) est réutilisée : pas de DNS, pas de TCP.
- Sinon **DNS** (`getaddrinfo` : nom → adresses IP), puis **TCP**, en essayant chaque adresse.
- En **https**, `ssl` chiffre la socket et **vérifie le certificat**. S'il n'est pas fiable, la fenêtre demande
  à l'utilisateur s'il accepte le risque (`accepter_certificat`) ; l'hôte est alors noté dans `certificats_acceptes`.

### 3. Requête — `construire_requete()`
Le **texte** de la requête : `GET /chemin HTTP/1.1`, `Host:` (obligatoire en 1.1), `User-Agent`, `Accept`,
`Accept-Encoding: gzip`, `Connection: keep-alive` ou `close`, les en-têtes ajoutés par les autres parties
(`Cookie`, `Authorization`, `If-None-Match`, `If-Modified-Since`…), et pour un POST `Content-Type` +
`Content-Length` (même à 0) + le corps. Chaque ligne finit par `\r\n` ; une ligne vide termine les en-têtes.

### 4. Réponse — `lire_reponse()`
- Ligne de statut, puis en-têtes jusqu'à la ligne vide (les `Set-Cookie` sont gardés à part).
  Les réponses intermédiaires `1xx` sont sautées.
- **Où s'arrête le corps ?** — la question clé de HTTP/1.1 :
  HEAD, 204, 304 → pas de corps ; `Transfer-Encoding: chunked` → morceaux « taille hexadécimale + données »
  jusqu'au morceau 0 ; `Content-Length` → exactement ce nombre d'octets (c'est ce qui permet le Keep-Alive) ;
  sinon → jusqu'à ce que le serveur ferme (et la connexion ne peut plus servir).
- `Content-Encoding: gzip` → décompression avec `zlib`. Le jeu de caractères vient de `Content-Type: …; charset=`.

### 5. Cookies — `recevoir_cookies()`, `entete_cookie()`
Chaque `Set-Cookie` est rangé dans `cookies[hôte]` ; `Max-Age=0` ou une date `Expires` passée l'efface.
Avant chaque requête, `entete_cookie()` fabrique l'en-tête `Cookie:`, **sans** les cookies `Secure` en http.
C'est ainsi que le serveur « se souvient » de nous : HTTP est sans état.

### 6. Cache — `duree_de_vie()`, `mettre_en_cache()`
- Après un `200` en GET, la réponse est gardée si elle a une durée (`max-age`) ou un validateur (`ETag`,
  `Last-Modified`). `no-store` → jamais gardée ; `no-cache` → gardée mais revalidée à chaque visite.
- Copie **fraîche** → aucune requête réseau. Sinon → requête **conditionnelle** ; si le serveur répond **304**,
  on affiche la copie. Un POST sur une adresse efface sa copie.
- Côté serveur, chaque page `200` reçoit un `ETag` (empreinte du contenu) : 2e visite → **304**.
  La durée de `/cache` (20 jours) se règle dans `serveur.py` : `vingt_jours = f"max-age={20 * 24 * 3600}"`.

### 7. Une requête complète — `requete_http()`
1. analyse de l'URL ; 2. cache (réponse directe, ou en-têtes conditionnels) ; 3. `Cookie` et `Authorization` ;
4. construction, connexion, envoi, lecture — si une connexion Keep-Alive **réutilisée** était fermée par le
   serveur, un seul nouvel essai sur une connexion neuve (jamais sur une neuve : un POST ne part pas deux fois) ;
5. garde ou ferme la connexion ; 6. cookies reçus, 304, mise en cache.

### 8. Naviguer — `naviguer()`, `charger_images()`
- **3xx** + `Location` → nouvelle adresse ; après un POST, 301/302/303 → GET (307/308 gardent le POST).
  Revenir sur une adresse déjà vue = **boucle** détectée ; 10 redirections au maximum.
- **401** + `WWW-Authenticate: Basic` → boîte de connexion → `Authorization: Basic base64(utilisateur:mot de passe)`
  (encodé, **pas chiffré** : seul https le protège). Mauvais mot de passe → redemandé (3 fois au maximum).
- `charger_images()` télécharge chaque `<img src>` ; une image en échec ne casse pas la page.

### 9. La fenêtre — `Page`, `Navigateur`
- `Page` affiche la page sur fond blanc ; ses images viennent de **nos** téléchargements (`loadResource`),
  jamais du réseau.
- `Navigateur.charger()` relie tout ; `afficher_page()` choisit l'affichage selon la méthode, le code et le
  `Content-Type` ; `clic_lien()` suit un lien (une `#ancre` défile sans requête) ; `revenir()` et
  `recharger_page()` pour ◀ et ↻ ; `afficher_memoire()` remplit l'onglet Cookies et cache.

---

## Vidéos (dossier `videos/`)

`00-tous-les-cas.mp4` montre tout à la suite. Chaque autre vidéo montre un cas :

| Vidéo | Cas | Parties du code |
|---|---|---|
| `01-accueil-liens-retour` | accueil, clic, ◀, `#ancre`, liens relatifs | 1, 9 |
| `02-images-keep-alive` | page + 3 images sur une seule connexion | 2, 8 |
| `03-sans-keep-alive` | une connexion TCP par ressource | 2, 7 |
| `04-redirections` | 302, 301, boucle | 8 |
| `05-post-201` | POST avec un corps → 201 Created | 3 |
| `06-post-303-get` | POST → 303 → GET | 8 |
| `07-head-et-204` | HEAD sans corps ; 204 garde la page | 4, 9 |
| `08-erreurs-404-403-500` | page inexistante, interdite, erreur serveur | 4 |
| `09-authentification` | 401 → mauvais mot de passe → bon → 200 | 8 |
| `10-cookies` | Set-Cookie, Secure, suppression | 5 |
| `11-cache-304` | 304, copie fraîche, ↻, désactiver / vider le cache | 6, 7 |
| `12-chunked-gzip-fermeture` | corps en morceaux, compressé, lu jusqu'à la fermeture | 4 |
| `13-types-de-contenu` | image seule, texte brut, accents | 4, 9 |
| `14-https` | certificat refusé → accepté → TLS 1.3 | 2 |
| `15-erreurs-reseau` | serveur arrêté, nom introuvable | 2 |
