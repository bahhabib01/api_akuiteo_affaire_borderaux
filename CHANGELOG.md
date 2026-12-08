# Historique des versions

Format inspiré de [Keep a Changelog](https://keepachangelog.com/fr/1.1.0/).

## [2.2.0] – 2026-12-02

### Ajouté
- Contrat du guide de déploiement : une instance par société (`fondasol`, `enviroc`, `senegal`), routes
  `/api/API_Akuiteo_SMI/{societe}/affaire/{numéro}` et `/bordereaux_prix/{numéro}`.
- Recherche multi-sociétés Akuiteo ordonnée (`AKUITEO_COMPANY_CODES`) avec contrôle d’appartenance.
- Basic Auth Argon2id (`API_PASSWORD_HASH`), configuration par `API_CONFIG_FILE`, `API_DOCS`, `API_DEMO`, `/healthz`.
- Scripts Windows : `Install-Services.ps1` (NSSM), `Restart-Api.ps1`, `Check-Akuiteo.ps1`, `hash_password.py`.
- Configuration Nginx prête à l’emploi (`deploy/nginx/`).

### Modifié
- Réponses au format NAV `{"@odata.context", "value": [ … ]}` ; contexte `Company('FONDASOL')`.
- Affaire introuvable : `200` avec `value` vide, comme NAV.
- `prodetis` remplacé par `senegal`.

### Sécurité
- Le service ne lit que son fichier de configuration et refuse de démarrer si elle est invalide.

## [1.2.0] – 2026-11-30

### Ajouté
- Bordereau de prix (`Bordereau_de_prix`) reconstitué à partir des devis Akuiteo.
- `$expand=Bordereau_de_prix` sur l’affaire ; options OData visibles dans Swagger.
- Complément de la fiche client via le CRM ; adresse de livraison nettoyée et tronquée aux longueurs NAV.

### Modifié
- Lecture de l’affaire par `POST /projectmanagement/projects/{id}/read` (adresse incluse).

## [1.0.0] – 2026-11-27

### Ajouté
- Première version : affaire Akuiteo au format NAV `FDS_PROJET_SMI` (39 champs), mapping YAML, OData, Basic Auth.
