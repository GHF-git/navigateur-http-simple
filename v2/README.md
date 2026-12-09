# Navigateur HTTP/1.1 — version 2 (simple mais complète)

Même style que la version simple (un seul fichier, pas de couleurs, widgets de base),
mais avec **toutes** les fonctions de la version complète.

| Fichier | Rôle |
|---|---|
| `navigateur.py` | le navigateur (≈ 430 lignes, 9 parties numérotées) |
| `serveur_demo.py` | serveur de démonstration : une adresse par cas (302, 401, cache, cookies, chunked…) |
| `tests/test_navigateur.py` | 32 vérifications automatiques |
| `videos/` | une vidéo sans texte par cas d'utilisation |

## Lancer

```bash
python3 -m venv .venv && source .venv/bin/activate && pip install PySide6
python3 serveur_demo.py      # terminal 1 : http://localhost:8080/ (+ https 8443)
python3 navigateur.py        # terminal 2
python3 tests/test_navigateur.py    # (optionnel) 32 vérifications, serveur lancé
```

Dans la fenêtre : **◀** retour · **GET / HEAD / POST** · adresse · corps du POST · case **Keep-Alive** · **Aller**.
À droite, 4 onglets : **Étapes**, **Requête envoyée**, **Réponse reçue**, **Cookies et cache**.

---

## Comment marche le code — chaque partie et sa responsabilité

Le trajet d'un clic sur « Aller » :

```
charger()                                 ← 9. la fenêtre lit l'adresse, la méthode, le corps
 └─ naviguer()                            ← 8. boucle : redirections 3xx et 401
     └─ requete_http()                    ← 7. UNE requête complète
         ├─ analyser_url()                ← 1. découpe l'adresse
         ├─ cache / cookies / identifiants← 6, 5, 8. ce qu'il faut ajouter à la requête
         ├─ construire_requete()          ← 3. le texte HTTP
         ├─ obtenir_connexion()           ← 2. DNS, TCP, TLS (ou connexion réutilisée)
         ├─ lire_reponse()                ← 4. statut, en-têtes, corps
         └─ recevoir_cookies() / mettre_en_cache()
 └─ charger_images()                      ← 8. les <img>, sur la même connexion
 └─ affichage : page + 4 onglets          ← 9.
```

Quatre **mémoires** globales, en haut du fichier, durent entre deux pages :
`connexions` (sockets ouvertes, pour le Keep-Alive), `cookies`, `cache`, `identifiants`.

### 1. URL — `analyser_url()`, `url_absolue()`
Découpe `http://localhost:8080/page?x=1#haut` en **schéma**, **hôte**, **port** (80 ou 443 par défaut),
**chemin** (le `#fragment` est retiré : il n'est jamais envoyé au serveur).
`url_absolue()` transforme un lien relatif (`/cible`, `page.html`) en adresse complète — utilisé pour
les liens cliqués, les `Location:` des redirections et les images.

### 2. Connexion — `obtenir_connexion()`, `fermer_connexion()`
- **Keep-Alive** : si une socket vers ce (schéma, hôte, port) est déjà dans `connexions`, on la réutilise :
  pas de DNS, pas de poignée de main TCP.
- Sinon **DNS** (`getaddrinfo` : nom → toutes les adresses IP), puis **TCP** (`create_connection`), en
  essayant chaque adresse (si `::1` échoue, on essaie `127.0.0.1`).
- En **https**, `ssl` chiffre la socket et vérifie le certificat (un certificat auto-signé est **refusé**).
- La socket est rangée dans `connexions` pour la suite.

### 3. Requête — `construire_requete()`
Fabrique le **texte** : `GET /chemin HTTP/1.1`, `Host:` (obligatoire en 1.1), `User-Agent`,
`Accept-Encoding: gzip`, `Connection: keep-alive` ou `close`, les en-têtes ajoutés par les autres parties
(`Cookie`, `Authorization`, `If-None-Match`…), et pour un POST `Content-Type` + `Content-Length` + le corps.
Chaque ligne finit par `\r\n`, une ligne vide termine les en-têtes.

### 4. Réponse — `lire_reponse()`
- Lit la **ligne de statut** (`HTTP/1.1 200 OK`) puis les **en-têtes** jusqu'à la ligne vide
  (les `Set-Cookie`, qui peuvent être plusieurs, sont gardés à part).
- Trouve **où s'arrête le corps** — la question clé de HTTP/1.1 :
  - HEAD, 204, 304 → pas de corps ;
  - `Transfer-Encoding: chunked` → morceaux « taille hexadécimale + données » jusqu'au morceau 0 ;
  - `Content-Length` → on lit exactement ce nombre d'octets (c'est ce qui permet le Keep-Alive) ;
  - sinon → on lit jusqu'à ce que le serveur ferme.
- `Content-Encoding: gzip` → décompression avec `zlib`.

### 5. Cookies — `recevoir_cookies()`, `entete_cookie()`
- Chaque `Set-Cookie: nom=valeur; …; Secure` est rangé dans `cookies[hôte]`. `Max-Age=0` = le serveur
  efface le cookie.
- Avant chaque requête, `entete_cookie()` fabrique l'en-tête `Cookie:` — **sauf** les cookies `Secure`
  quand on est en http (non chiffré). C'est ainsi que le serveur « se souvient » de nous : HTTP est sans état.

### 6. Cache — `duree_de_vie()`, `mettre_en_cache()`
- Après un `200` en GET, la réponse est gardée si elle a une durée (`Cache-Control: max-age=N`) ou un
  validateur (`ETag`, `Last-Modified`). `no-store` → jamais gardée.
- Utilisé dans la partie 7 : copie **fraîche** → aucune requête réseau ; copie **expirée** → requête
  conditionnelle (`If-None-Match` / `If-Modified-Since`) et si le serveur répond **304**, on affiche la copie.

### 7. Une requête complète — `requete_http()`
Le chef d'orchestre d'**un** échange, dans l'ordre :
1. analyse de l'URL ;
2. **cache** : réponse directe si fraîche, sinon ajout des en-têtes conditionnels ;
3. ajout de `Cookie` et d'`Authorization` si on les connaît ;
4. construction, `obtenir_connexion()`, envoi, `lire_reponse()` — si une connexion Keep-Alive avait été
   fermée par le serveur entre-temps, **un seul nouvel essai** avec une connexion neuve ;
5. garde ou ferme la connexion (`Connection: close`, ou case Keep-Alive décochée) ;
6. range les cookies reçus ; gère le **304** ; met en cache.

### 8. Naviguer — `naviguer()`, `charger_images()`
- Boucle (10 fois au maximum → une **boucle** de redirections est détectée) :
  - **3xx** + `Location` → on recommence à la nouvelle adresse ; après un POST, 301/302/303 → GET ;
  - **401** + `WWW-Authenticate: Basic` → `demander_identifiants()` (boîte de dialogue),
    `Authorization: Basic base64(utilisateur:motdepasse)`, puis nouvel essai ; mauvais mot de passe → oublié.
- `charger_images()` télécharge chaque `<img src>` de la page : avec le Keep-Alive, toutes passent par la
  **même connexion**.

### 9. La fenêtre — `Page`, `Navigateur`
- `Page` affiche le HTML ; ses images viennent de **nos** téléchargements (`loadResource`), jamais du réseau.
- `Navigateur` : la barre d'outils, et 4 onglets. `charger()` relie tout : lit les champs, appelle
  `naviguer()`, affiche la page, la requête brute, la réponse brute, les étapes, et l'état des mémoires
  (`afficher_memoire()`). `clic_lien()` suit un lien, `revenir()` utilise l'historique.

---

## Cas d'utilisation (et vidéo correspondante)

| Vidéo | Cas | Partie du code |
|---|---|---|
| `01-page-images-keep-alive` | page + 3 images sur une seule connexion | 2, 4, 8 |
| `02-sans-keep-alive` | case décochée → une connexion par ressource | 2, 7 |
| `03-redirection` | 302 suivie automatiquement | 8 |
| `04-post-201` | POST avec un corps → 201 Created | 3 |
| `05-post-303-get` | POST → 303 → GET | 8 |
| `06-head` | HEAD : en-têtes sans corps | 4 |
| `07-erreurs-404-403-500` | codes d'erreur | 4 |
| `08-authentification` | 401 → boîte de connexion → 200 | 8 |
| `09-cookies` | Set-Cookie, cookie Secure non envoyé, suppression | 5 |
| `10-cache-et-304` | copie fraîche (aucune requête) puis 304 | 6, 7 |
| `11-chunked-et-gzip` | corps en morceaux, corps compressé | 4 |
| `12-https-et-erreurs-reseau` | certificat refusé, adresse introuvable | 2 |
| `13-retour` | bouton ◀ (et le cache au retour) | 9, 6 |
| `00-tous-les-cas` | tout à la suite | |
