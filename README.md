# Navigateur HTTP/1.1 — version simple

> **Le projet rendu est dans le dossier [`v2/`](v2/)** : navigateur complet, serveur de test, tests, vidéos et exposé
> ([`v2/README.md`](v2/README.md) : installation et exécution).
> Ghassen Frikha et Ayoub Ben Hamed, TD1, *Administration et sécurité des serveurs web*, ISIMS.
>
> La racine contient une première version minimale, gardée pour apprendre.

La version **la plus simple possible** du navigateur demandé en *Administration et sécurité des serveurs web* :
un seul fichier (`navigateur_simple.py`, ~200 lignes), sans bibliothèque HTTP.
La version complète (cache, cookies, auth, Keep-Alive…) est dans le dépôt `GHF-git/navigateur-http`.

## Lancer

```bash
python3 -m venv .venv && source .venv/bin/activate && pip install PySide6
python3 serveur_test.py          # terminal 1 : le serveur de test (port 8000)
python3 navigateur_simple.py     # terminal 2 : le navigateur
```

## Ce que fait le programme

| Étape | Fonction | Ce qui se passe |
|---|---|---|
| 1. URL | `analyser_url()` | découpe `http://localhost:8000/page2.html` en schéma, hôte, port, chemin |
| 2. DNS | `socket.gethostbyname()` | nom → adresse IP |
| 3. TCP | `socket.create_connection()` | connexion au serveur (poignée de main faite par le système) |
| 4. TLS | `ssl.wrap_socket()` | seulement en https |
| 5. Envoi | `sock.sendall()` | la requête est du texte : `GET /page HTTP/1.1`, `Host:`, ligne vide |
| 6. Réception | `sock.recv()` en boucle | on lit jusqu'à la fermeture (`Connection: close`) |
| 7. Statut | `partition(b"\r\n\r\n")` | sépare en-têtes et corps, lit `HTTP/1.1 200 OK` |
| 8. Corps | `decoder_chunked()` | recolle les morceaux si `Transfer-Encoding: chunked` |
| Redirections | `naviguer()` | suit `Location:` pour 301/302/303/307/308 (5 max) |

## À essayer

- `http://localhost:8000/` → 200 OK
- lien « Ancienne page » → 301 puis 200 (2 requêtes dans l'onglet Étapes)
- lien « Page inexistante » → 404
- `http://example.com/` → un vrai site sur Internet

## Ce qui manque volontairement (voir `v2/` pour la version avec toutes les fonctions)

Keep-Alive (on ferme la connexion à chaque requête), cache / 304, cookies, authentification, gzip, images, POST.

## Vidéos

**Présentation (avec légendes)** — `videos/presentation/`

| Fichier | Durée | Contenu |
|---|---|---|
| `navigateur-simple-1-utilisation.mp4` | 1 min 30 | lancer le serveur et le navigateur, les 3 onglets, redirection 301, 404 |
| `navigateur-simple-2-fonctionnement.mp4` | 2 min 02 | le code expliqué fonction par fonction |

**Cas d'utilisation (sans texte, enregistrement d'écran)** — `videos/cas-utilisation/`

| Fichier | Durée | Cas |
|---|---|---|
| `00-tous-les-cas.mp4` | 1 min 15 | les 7 cas à la suite |
| `01-charger-une-page.mp4` | 16 s | taper une adresse, voir la requête et la réponse |
| `02-naviguer-avec-les-liens.mp4` | 13 s | cliquer des liens |
| `03-redirection-301.mp4` | 10 s | 301 suivie automatiquement |
| `04-erreur-404.mp4` | 9 s | page inexistante |
| `05-reponse-chunked.mp4` | 11 s | corps envoyé en morceaux (serveur de démo du grand projet) |
| `06-adresse-introuvable.mp4` | 7 s | erreur DNS |
| `07-https-certificat-refuse.mp4` | 8 s | certificat auto-signé refusé par TLS |
