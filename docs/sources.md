# Sources d'offres

| Source | Type | Clé | Description complète | Peut être préparée automatiquement |
|---|---|---|---|---|
| **Indeed** | pages de résultats + annonce (Scrapling) | non | oui (annonce ouverte) | oui |
| **HelloWork** | pages de résultats + JSON-LD de l'annonce (Scrapling) | non | oui | oui |
| **StudentJob** | page « job étudiant Lyon » + JSON-LD (Scrapling) | non | oui | oui (annonces publicitaires filtrées) |
| **JobToday** | offres « maison » à temps partiel + JSON-LD (Scrapling) | non | oui | oui |
| Teamtailor (Normal, Bocuse, Five Guys…) | RSS d'enseigne | non | oui | oui |
| Flatchr (Aux Merveilleux de Fred…) | JSON public | non | souvent | oui |
| **France Travail** | API officielle | oui (gratuite) | oui | oui |
| Jooble | API agrégateur | oui (gratuite) | extrait | non → liste « à vérifier » |
| Adzuna | API agrégateur | oui (gratuite) | extrait | non → liste « à vérifier » |
| `inbox/` (favori « Importer l'offre ») | fichier local | non | oui | oui |
| Métropole, Département, emploi-territorial | RSS public | non | — | désactivées (postes en semaine, lieu absent, flux national non filtré) |

Les API sont appelées sans consulter leur `robots.txt` (`Disallow: /` vise les robots d'indexation,
pas les clients authentifiés d'une API documentée). Les sites web, eux, restent soumis à `robots.txt`.

## France Travail (≈ 10 minutes)

C'est la source la plus utile : c'est aussi celle de « 1jeune1solution — jobs étudiants », et elle inclut
des offres reprises de sites partenaires. Les recherches sont limitées au temps partiel (`tempsPlein=false`)
dans un rayon de `radius_km` autour de Lyon.

1. Créer un compte sur <https://francetravail.io> (rubrique « Espace développeur »).
2. *Mes applications* → *Créer une application* (nom libre, ex. « JobForMe »).
3. Dans l'application, ajouter l'API **« Offres d'emploi v2 »** (accès immédiat).
4. Copier l'identifiant client et la clé secrète dans `FT_CLIENT_ID` / `FT_CLIENT_SECRET`
   (`.env.local` et secrets GitHub).

## Jooble

Formulaire sur <https://jooble.org/api/about> ; la clé arrive par e-mail → `JOOBLE_API_KEY`.

## Adzuna

Inscription sur <https://developer.adzuna.com> → `ADZUNA_APP_ID` et `ADZUNA_APP_KEY`.

## Indeed et HelloWork (Scrapling)

`studentjob/sources/scraped.py`. Requêtes HTTP qui imitent Chrome (`curl_cffi`), pas de navigateur.

- Indeed : `fr.indeed.com/jobs?q=…&l=Lyon (69)&radius=15&sort=date&fromage=14`, les cartes sont lues
  dans le JSON de la page, puis `viewjob?jk=…` donne la description complète, le contrat et les horaires.
- HelloWork : `recherche.html?k=…&l=Lyon&ctt=pt&d=w` (temps partiel, moins d'une semaine) ; le lieu et le
  contrat sont lus sur la carte, l'annonce complète dans son JSON-LD `JobPosting`.
- Avant d'ouvrir une annonce : hors département 69, hors communes ciblées, temps plein, stage ou poste
  d'encadrement → ignorée. Une offre déjà stockée complète est rafraîchie sans être rouverte.
- Si le site renvoie une page de vérification, la source s'arrête pour cette exécution (`blocked`).

Ces sites interdisent la collecte automatique dans leurs conditions : garde des volumes faibles
(`max_source_pages`, `scrape_details_per_run`). Depuis GitHub Actions (IP de datacenter), Indeed peut
refuser ; en local (IP résidentielle) cela fonctionne.

## Sites examinés et non branchés

| Site | Raison |
|---|---|
| Jobaviz (CROUS) | protection anti-robots Anubis sur toutes les pages + `Disallow: /recherche/` |
| 1jeune1solution | `Disallow: /jobs-etudiants/` ; ses offres d'emploi viennent de France Travail (couvert par l'API) |
| Welcome to the Jungle | refuse les robots (403 CloudFront jusque sur robots.txt) ; surtout CDI et stages |
| JobTeaser | application JavaScript sans données dans la page, offres surtout stages/alternance via les écoles |
| Wizbii | `Disallow: /search/`, surtout alternance et premiers emplois |
| iQuesta | stages, alternance et jeunes diplômés |

Pour une annonce intéressante sur l'un de ces sites, utilise le favori « Importer l'offre ».

Une même offre publiée sur plusieurs sites (même employeur, même intitulé) n'est préparée et listée qu'une
fois : les copies suivantes passent à l'étape `duplicate`.

## StudentJob, JobTeaser et autres sites (import manuel)

Utilise le favori **« Importer l'offre »** : ouvre [importer-offre.html](importer-offre.html)
dans ton navigateur et glisse le bouton dans la barre de favoris. Sur une annonce, un clic télécharge
`offre-….json` (données structurées de la page, ou le texte que tu as sélectionné).
`scripts/local` déplace ces fichiers de ton dossier Téléchargements vers `inbox/`.

Lance de préférence `scripts/local run --inbox-only` en local : la base locale est distincte de celle de
GitHub Actions, une recherche complète en local renverrait des offres déjà envoyées.

## Plateformes de missions (StaffMe, Side, StudentPop…)

Elles fonctionnent par application mobile avec inscription ; les missions y sont proposées directement
aux profils inscrits. Aucune intégration possible ni nécessaire : inscris-toi et active leurs notifications.

## Ajouter une enseigne

Beaucoup d'enseignes publient un flux Teamtailor (`https://<entreprise>.teamtailor.com/jobs.rss`) ou une
page Flatchr (`https://careers.flatchr.io/company/<slug>.json`). Ajoute-la dans `settings.yaml` :

```yaml
feeds:
  - {name: mon-enseigne, company: Mon Enseigne, format: teamtailor, url: 'https://…/jobs.rss'}
flatchr: [mon-slug]
```
