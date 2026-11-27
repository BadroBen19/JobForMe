# JobForMe — StudentJobAgent

Trouve des jobs étudiants **exclusivement le week-end (10–16 h/semaine)** autour de Mermoz-Pinel (Lyon 8e),
prépare pour chaque offre compatible un CV d'une page adapté, une lettre de motivation et un message de
candidature, et envoie le tout sur Telegram. Tourne seul sur le PC : 2 min après chaque démarrage, puis
toutes les 30 minutes, jour et nuit (un créneau manqué pendant la veille est rattrapé au réveil). Indeed et
HelloWork : un mot-clé par passage, chacun relancé toutes les 2 h.

## Comment ça marche

```
Sources ──► Collecte ──► SQLite (dédoublonnage) ──► Analyse ──┬─► rejetée (lieu, temps plein, semaine…)
                                                             ├─► à vérifier ──► liste Telegram 🔎
                                                             └─► sélectionnée ──► CV PDF + lettre ──► Telegram 📎
```

1. **Collecte** — **Indeed** et **HelloWork** (via [Scrapling](https://github.com/D4Vinci/Scrapling)),
   flux RSS d'enseignes (Teamtailor), pages carrières Flatchr, API France Travail / Jooble / Adzuna,
   et le dossier `inbox/` (offres importées à la main avec le favori « Importer l'offre »).
2. **Stockage** — `state/jobs.sqlite`. Une même offre vue sur deux sites n'est gardée qu'une fois.
3. **Extraction** — contrat, heures/semaine, jours, salaire, expérience, à partir du texte de l'annonce.
4. **Score sur 100** — week-end exclusif (35), heures (25), lieu (15), débutant accepté (10),
   fraîcheur (10), CDI étudiant (5). Une offre n'est *sélectionnée* que si le week-end exclusif est
   **confirmé**, les heures sont connues, la description est complète et le score ≥ `threshold`.
5. **Dossier de candidature** — `applications/<offre>/` : `tailored_cv.pdf`, `cover_letter.txt`,
   `application_message.txt`, `changes_report.json`. Le CV (gabarit
   [ats.tex](studentjob/templates/ats.tex)) est sur une colonne, en Noto Sans, sans tableau ni icône ;
   chaque PDF est vérifié : une page, et tout le texte ressort de l'extraction exactement et dans l'ordre.
   Le CV n'est construit qu'à partir de faits de ton CV maître ; l'IA (optionnelle) ne peut que les réordonner.
6. **Telegram** — pour chaque offre sélectionnée, un album : `CV_Adem_BENBLAL_<Employeur>.pdf` avec la fiche
   de l'offre (poste, lieu et distance, contrat, heures, salaire, score, points à vérifier, lien pour postuler)
   et `Lettre_…pdf` avec le message de candidature à copier d'un appui. Plus une liste des offres
   « à vérifier » (plausibles mais non confirmées), chaque offre n'y apparaissant qu'une fois.
7. **Sauvegarde** — en local, tout reste dans `state/` et `applications/`. Le workflow GitHub (lancement
   manuel seulement) chiffre la base et les dossiers sur la branche `studentjob-state` du dépôt **privé**.

## Mise en route

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[scrape]"
cp .env.example .env.local          # puis remplis les valeurs
scripts/local init chemin/vers/master_cv.tex
scripts/local preview               # génère resume/ats_master.pdf pour vérifier le rendu
scripts/local run                   # une recherche complète
```

Il faut XeLaTeX (`texlive-xetex`) ou [Tectonic](https://tectonic-typesetting.github.io) (`TECTONIC=…`),
`poppler-utils` (`pdfinfo`, `pdftotext`) et la police Noto Sans (`fonts-noto-core`).

### Commandes

| Commande | Effet |
|---|---|
| `scripts/local run` | collecte + analyse + préparation + Telegram |
| `scripts/local run --inbox-only` | traite seulement `inbox/` (offres importées à la main) |
| `scripts/local status` | nombre d'offres par étape et par statut d'envoi |
| `scripts/local jobs --stage review` | liste les offres d'une étape (JSON) |
| `scripts/local resolve-delivery <id> received\|absent` | après un envoi Telegram incertain ou refusé |

### Lancement automatique (PC)

```bash
scripts/install-timer.sh            # installe / met à jour le minuteur systemd (utilisateur, sans root)
scripts/install-timer.sh --remove   # le désinstalle
systemctl --user list-timers jobforme.timer   # prochain passage
journalctl --user -u jobforme -f              # journal des passages
```

### GitHub Actions (lancement manuel)

Secrets du dépôt (Settings → Secrets and variables → Actions) :

| Secret | Obligatoire | Rôle |
|---|---|---|
| `MASTER_CV_B64` | oui | `base64 -w0 resume/master_cv.tex` |
| `STATE_ENCRYPTION_KEY` | oui | `python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"` |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | pour Telegram | + variable `STUDENTJOB_TELEGRAM=1` |
| `FT_CLIENT_ID`, `FT_CLIENT_SECRET` | recommandé | France Travail, voir [docs/sources.md](docs/sources.md) |
| `JOOBLE_API_KEY`, `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | optionnel | agrégateurs |

Une source sans clé est simplement ignorée. Le workflow `Tests` lance la suite complète à chaque push.

## Indeed et HelloWork

Lus avec Scrapling (`scrapers: [indeed, hellowork]` dans `settings.yaml`) : pages de résultats pour chaque
mot-clé de `scrape_queries` autour de Lyon, puis ouverture des annonces nouvelles, dans la zone et à temps
partiel (au plus `scrape_details_per_run` par site et par exécution, une requête toutes les 5–7 s).
Une offre déjà connue n’est pas rouverte. Ces sites interdisent la collecte automatique dans leurs
conditions d'utilisation : usage personnel et faible volume uniquement. Ils peuvent bloquer les adresses
IP de GitHub Actions ; la source est alors signalée en erreur sans interrompre les autres.

Pour tout autre site (StudentJob, JobTeaser, page carrière d'une enseigne…), le favori
**« Importer l'offre »** ([docs/importer-offre.html](docs/importer-offre.html)) envoie l'annonce dans `inbox/`.

## Réglages

Tout est dans [settings.yaml](settings.yaml) : domicile (`centre`), `radius_km`, communes acceptées,
seuil de sélection, sources, mots-clés de recherche, fournisseur d'IA.
