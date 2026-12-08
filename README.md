# API Akuiteo → SMI

![Python](https://img.shields.io/badge/Python-3.12%20%7C%203.13-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.165-009688?logo=fastapi&logoColor=white)
![Tests](https://img.shields.io/badge/tests-101%20passed-2ea44f)
![Plateforme](https://img.shields.io/badge/d%C3%A9ploiement-Windows%20Server%20%7C%20NSSM%20%7C%20Nginx-0078D6?logo=windows&logoColor=white)

Service d’intégration qui remplace les web services OData de **Microsoft Dynamics NAV** par l’ERP **Akuiteo** pour l’application **SMI** de Fondasol.

À partir d’un **numéro d’affaire** saisi dans SMI, le service lit l’affaire et ses devis dans Akuiteo, puis les renvoie **exactement au format OData de NAV** : mêmes champs, même ordre, mêmes types. SMI n’a donc presque rien à modifier.

| Donnée | Entité NAV reproduite | Route |
|---|---|---|
| Affaire | `FDS_PROJET_SMI` (39 champs) | `/api/API_Akuiteo_SMI/{societe}/affaire/{numéro}` |
| Bordereau de prix | `Bordereau_de_prix` (12 champs par ligne) | `/api/API_Akuiteo_SMI/{societe}/bordereaux_prix/{numéro}` |

---

## Sommaire

1. [Fonctionnalités](#fonctionnalités)
2. [Architecture](#architecture)
3. [Contrat d’API](#contrat-dapi)
4. [Recherche multi-sociétés](#recherche-multi-sociétés)
5. [Correspondance des données (mapping)](#correspondance-des-données-mapping)
6. [Structure du projet](#structure-du-projet)
7. [Démarrage rapide (poste de développement)](#démarrage-rapide-poste-de-développement)
8. [Configuration](#configuration)
9. [Tests](#tests)
10. [Déploiement en production](#déploiement-en-production)
11. [Exploitation et supervision](#exploitation-et-supervision)
12. [Sécurité](#sécurité)
13. [Dépannage](#dépannage)
14. [Points ouverts](#points-ouverts)

---

## Fonctionnalités

- **Compatibilité NAV** : réponses `{"@odata.context": …, "value": [ … ]}` identiques à celles de NAV, y compris `@odata.etag` pour le bordereau et `Company('FONDASOL')` dans le contexte.
- **Une instance par société** (`fondasol`, `enviroc`, `senegal`), chacune avec son port, son compte et son fichier de configuration.
- **Recherche multi-sociétés Akuiteo** dans un ordre défini (par exemple FONDA, puis les autres sociétés Fondasol), avec contrôle d’appartenance de chaque affaire.
- **Bordereau de prix** reconstitué à partir des lignes de devis Akuiteo (articles, phases, quantités, prix).
- **Mapping déclaratif en YAML** : chaque champ NAV indique sa source Akuiteo, ses valeurs de repli, ses transformations et son statut de validation.
- **Sécurité** : Basic Auth avec hash **Argon2id**, secrets hors du code, documentation désactivée par défaut, échec immédiat si la configuration est invalide.
- **Robustesse** : délais maximaux, nouveaux essais automatiques sur Akuiteo, cache court, journalisation de chaque appel sans données sensibles.
- **Exploitation Windows** : services NSSM, scripts PowerShell pour Rundeck, configuration Nginx fournie.
- **101 tests automatisés** contre un faux Akuiteo reproduisant les réponses réelles.

---

## Architecture

```mermaid
flowchart LR
    SMI["Application SMI<br/>(Amiltone)"] -- "HTTPS + Basic Auth" --> NGINX["Nginx<br/>n8n.fondasol.fr:443"]
    NGINX -- "/fondasol/*" --> F["Service fondasol<br/>127.0.0.1:8001"]
    NGINX -- "/enviroc/*" --> E["Service enviroc<br/>127.0.0.1:8002"]
    NGINX -- "/senegal/*" --> S["Service senegal<br/>127.0.0.1:8003"]
    NGINX -- "/ (inchangé)" --> N8N["n8n<br/>:5678"]
    F & E & S -- "HTTPS + jeton API<br/>X-Company-code" --> AK[("Akuiteo<br/>API REST v5")]
    RD["Rundeck"] -. "WinRM : redémarrage,<br/>contrôle de santé" .-> F & E & S
```

Les trois services n’écoutent **qu’en local** (`127.0.0.1`). Seul Nginx, déjà en place devant n8n, est exposé sur Internet (port 443).

### Traitement d’un appel

```mermaid
sequenceDiagram
    participant SMI
    participant API as Service FastAPI
    participant AK as Akuiteo
    SMI->>API: GET /fondasol/affaire/AVV.13T.01 (Basic Auth)
    API->>API: Vérification Argon2id
    loop Sociétés configurées, dans l’ordre
        API->>AK: POST /projectmanagement/projects/{n°}/read (X-Company-code)
        AK-->>API: Affaire ou 404
    end
    API->>API: Contrôle d’appartenance + mapping YAML
    API-->>SMI: {"@odata.context": …, "value": [affaire]}
```

### Appels Akuiteo utilisés

| Besoin | Appel Akuiteo |
|---|---|
| Lire une affaire avec ses détails (client, adresse, responsables…) | `POST /projectmanagement/projects/{id}/read` |
| Compléter la fiche client si besoin | `GET /crm/customers/{id}` |
| Trouver les devis d’une affaire | `POST /sales/quotations/search` (critère `lineCriteria.projectCriteria.id`) |
| Relire un devis incomplet (articles, phases) | `POST /sales/quotations/{id}/read` |
| Vérifier le jeton | `GET /security/users/me` |

---

## Contrat d’API

URL de base : `https://n8n.fondasol.fr/api/API_Akuiteo_SMI`

| Société | Affaire | Bordereau de prix | Compte Basic | Port local |
|---|---|---|---|---|
| fondasol | `/fondasol/affaire/{numéro}` | `/fondasol/bordereaux_prix/{numéro}` | `api_fondasol` | 8001 |
| enviroc | `/enviroc/affaire/{numéro}` | `/enviroc/bordereaux_prix/{numéro}` | `api_enviroc` | 8002 |
| senegal | `/senegal/affaire/{numéro}` | `/senegal/bordereaux_prix/{numéro}` | `api_senegal` | 8003 |

Le numéro d’affaire est placé **en clair à la fin de l’URL**, sans quote ni encodage. Les chemins sont sensibles à la casse, et les noms de société s’écrivent en minuscules.

### Affaire

```http
GET /api/API_Akuiteo_SMI/fondasol/affaire/AVV.13T.01
Authorization: Basic <api_fondasol:mot de passe>
```

```json
{
  "@odata.context": "https://n8n.fondasol.fr/api/API_Akuiteo_SMI/fondasol/ODataV4/$metadata#Company('FONDASOL')/FDS_PROJET_SMI",
  "value": [
    {
      "No": "AVV.13T.01",
      "Bill_to_Customer_No": "C000000001",
      "Search_Description": "AFFAIRE AVANT VENTES ETABLISSEMENT 13T",
      "Description": "Affaire Avant Ventes Etablissement 13T",
      "Job_Status": "Open",
      "Bill_to_Name": "METROPOLE EUROPEENNE DE LILLE",
      "Creation_Date": "2026-11-20",
      "Closing_Date": "0001-01-01",
      "…": "39 champs au total, dans l’ordre NAV",
      "Contract_Invoiced_Price": 0
    }
  ]
}
```

### Bordereau de prix

```http
GET /api/API_Akuiteo_SMI/fondasol/bordereaux_prix/AVV.13T.01
```

```json
{
  "@odata.context": "https://n8n.fondasol.fr/api/API_Akuiteo_SMI/fondasol/ODataV4/$metadata#Company('FONDASOL')/Bordereau_de_prix",
  "value": [
    {
      "@odata.etag": "W/\"U08uRk9OREEyNjAwMDAx…\"",
      "Job_No": "AVV.13T.01",
      "Job_Task_No": "GT",
      "Line_Type": "Billable",
      "Document_No": "SO.FONDA2600001",
      "Type": "Item",
      "No": "GT0001",
      "Description_for_sales_quote": "Gestion de projet",
      "Unit_of_Measure_Code": "FT",
      "Quantity": 1,
      "Unit_Price": 1000,
      "Line_Amount": 1000
    }
  ]
}
```

### Codes de réponse

| Code | Signification |
|---|---|
| `200` | Succès. `value` est **vide** si l’affaire est introuvable, ou si elle n’a aucun devis retenu (comportement identique à NAV). |
| `401` | Identifiants absents ou incorrects (en-tête `WWW-Authenticate: Basic`). |
| `502` | Akuiteo injoignable ou en erreur (jeton expiré, timeout…). Le détail figure dans les journaux. |

L’en-tête de réponse **`X-Akuiteo-Company`** indique la société Akuiteo dans laquelle l’affaire a été trouvée (`FONDA`, `SENEG`…).

### Compatibilité OData NAV

Les URL de type NAV restent disponibles sous chaque société, avec les options `$filter`, `$select`, `$orderby`, `$top`, `$skip`, `$count` et `$expand` :

```
/fondasol/ODataV4/Company('FONDASOL')/FDS_PROJET_SMI?$filter=No eq 'AVV.13T.01'
/fondasol/ODataV4/Company('FONDASOL')/FDS_PROJET_SMI('AVV.13T.01')?$expand=Bordereau_de_prix
/fondasol/ODataV4/Company('FONDASOL')/Bordereau_de_prix?$filter=Job_No eq 'AVV.13T.01' and Job_Task_No eq 'GT'
```

### Routes techniques

| Route | Authentification | Rôle |
|---|---|---|
| `GET /healthz` | Non (non publiée par Nginx) | Santé locale : `{"status":"OK","societe":"fondasol"}` |
| `GET /{societe}/health/akuiteo` | Oui | Vérifie le jeton Akuiteo et la connexion |
| `GET /{societe}/mapping` | Oui | État du mapping, champ par champ |
| `POST /{societe}/cache/refresh` | Oui | Vide le cache pour forcer une relecture d’Akuiteo |
| `GET /{societe}/docs` | Non | Swagger, **uniquement si `API_DOCS=true`** |

---

## Recherche multi-sociétés

Chaque instance cherche l’affaire dans **ses** sociétés Akuiteo, dans l’ordre de `AKUITEO_COMPANY_CODES`, et s’arrête à la première trouvée.

| Instance | `AKUITEO_COMPANY_CODES` (exemple) |
|---|---|
| fondasol | `FONDA,FCONS,FONDG,FPART` |
| enviroc | `RETFR,SCONS` |
| senegal | `SENEG` |

Garanties :

- **Isolation** : chaque code société n’appartient qu’à une seule instance. Une affaire de FONDA n’est jamais visible par le service senegal.
- **Contrôle d’appartenance** : une affaire dont le `companyCode` ne correspond pas à la société interrogée est ignorée, même si Akuiteo la renvoie.
- **Le tenant ne vient jamais de l’appel** : les sociétés interrogées sont fixées par le fichier de configuration, pas par SMI.
- **Cohérence** : le bordereau et la fiche client sont lus dans la société où l’affaire a été trouvée. Cette société est mise en cache 60 secondes.
- Une société refusée au compte technique (403) est ignorée, avec un avertissement dans les journaux.

---

## Correspondance des données (mapping)

Le mapping est **déclaratif** : il suffit de modifier un fichier YAML, sans toucher au code.

| Fichier | Entité | Champs |
|---|---|---|
| `mapping/fds_projet_smi.yaml` | Affaire | 39 |
| `mapping/bordereau_de_prix.yaml` | Bordereau de prix | 12 |

Exemple de définition d’un champ :

```yaml
Delivery_City:
  source: address.city          # chemin dans la réponse Akuiteo
  transform: [strip]            # transformations successives
  max_length: 30                # longueur maximale NAV
  status: confirmé              # confirmé | à confirmer | à compléter
  note: 'Espaces en trop supprimés.'
```

Possibilités : plusieurs sources de repli (`source: [a, b]`), constante (`const`), gabarit (`template: "FONDAW2K\\{manager.code}"`), transformations `strip`, `upper`, `lower`, `no_accents`, `date`, `number`, `bool`, `join_pipe`, tables de correspondance (`map:<table>`), et valeurs par défaut NAV par type (`""`, `0`, `false`, `"0001-01-01"`).

### État actuel

| Entité | Confirmé | À confirmer | À compléter |
|---|---|---|---|
| `FDS_PROJET_SMI` | 12 | 16 | 11 |
| `Bordereau_de_prix` | 10 | 2 | 0 |

- **Confirmé** : source validée sur des données réelles.
- **À confirmer** : source proposée, à valider avec le métier.
- **À compléter** : aucune source identifiée dans Akuiteo (donnée personnalisée ou calcul à définir). Le service renvoie la valeur par défaut NAV.

Le détail, champ par champ, est consultable sur la route `/{societe}/mapping`.

---

## Structure du projet

```
.
├── main.py                       # Point d’entrée : uvicorn main:app
├── app/
│   ├── main.py                   # Application FastAPI, routes, cache, contrat SMI
│   ├── config.py                 # Configuration (pydantic-settings, API_CONFIG_FILE)
│   ├── security.py               # Basic Auth Argon2id
│   ├── akuiteo.py                # Client Akuiteo (jeton, retries, multi-sociétés)
│   ├── mapping.py                # Moteur de mapping YAML → format NAV
│   ├── bordereau.py              # Lignes de devis → lignes de bordereau
│   ├── odata.py                  # $filter, $select, $orderby, $top, $skip, $count
│   ├── cache.py                  # Cache TTL asynchrone
│   └── demo.py                   # Données fictives (API_DEMO=true)
├── mapping/
│   ├── fds_projet_smi.yaml       # 39 champs de l’affaire
│   └── bordereau_de_prix.yaml    # 12 champs du bordereau
├── config/
│   ├── fondasol.env.example      # Modèles de configuration (les .env réels ne sont pas versionnés)
│   ├── enviroc.env.example
│   └── senegal.env.example
├── scripts/
│   ├── hash_password.py          # Génère un hash Argon2id
│   ├── explore_akuiteo.py        # Exploration des champs remplis dans Akuiteo
│   ├── Install-Services.ps1      # Crée les 3 services Windows (NSSM)
│   ├── Restart-Api.ps1           # Redémarrage + contrôle de santé (Rundeck)
│   └── Check-Akuiteo.ps1         # Sonde métier : jeton Akuiteo (Rundeck)
├── deploy/nginx/                 # Routes Nginx prêtes à insérer
├── tests/                        # 101 tests (faux Akuiteo, contrat SMI, mapping, OData)
├── Dockerfile
├── requirements.txt              # Dépendances figées
└── requirements-dev.txt          # + pytest
```

---

## Démarrage rapide (poste de développement)

**Prérequis** : Python 3.12 ou 3.13, et un jeton API Akuiteo.

```powershell
git clone <url-du-depot> akuiteo-smi-api
cd akuiteo-smi-api
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt

Copy-Item .env.example .env      # puis renseigner AKUITEO_API_TOKEN, API_USERNAME, API_PASSWORD
python -m pytest -q              # 101 passed
python -m uvicorn main:app --port 8000
```

Ouvrir ensuite :
- Swagger : `http://127.0.0.1:8000/api/API_Akuiteo_SMI/fondasol/docs` (avec `API_DOCS=true`) ;
- une affaire : `http://127.0.0.1:8000/api/API_Akuiteo_SMI/fondasol/affaire/AVV.13T.01`.

En développement, un mot de passe en clair (`API_PASSWORD`) est accepté si aucun hash n’est fourni. **En production, seul `API_PASSWORD_HASH` doit être utilisé.**

---

## Configuration

Chaque service lit **uniquement** le fichier désigné par `API_CONFIG_FILE`. Les variables d’environnement de la machine sont alors ignorées. Sans `API_CONFIG_FILE`, le fichier `.env` du dossier courant est utilisé.

| Variable | Obligatoire | Défaut | Rôle |
|---|---|---|---|
| `API_SOCIETE` | ✅ | | `fondasol`, `enviroc` ou `senegal` : préfixe des routes |
| `API_USERNAME` | ✅ | | Identifiant Basic attendu de SMI |
| `API_PASSWORD_HASH` | ✅ (prod) | | Hash Argon2id du mot de passe, entre quotes simples |
| `API_DOCS` | | `false` | Active Swagger (test uniquement) |
| `API_DEMO` | | `false` | Réponses fictives, sans appel à Akuiteo |
| `AKUITEO_BASE_URL` | | `https://fondasol-test.myakuiteo.com/akuiteo/rest` | URL de l’API Akuiteo |
| `AKUITEO_API_TOKEN` | ✅ | | Jeton du compte technique Akuiteo |
| `AKUITEO_COMPANY_CODES` | | `FONDA` | Sociétés Akuiteo, dans l’ordre de recherche |
| `AKUITEO_TIMEOUT_SECONDS` | | `60` | Délai maximal d’un appel Akuiteo |
| `AKUITEO_MAX_RETRIES` | | `3` | Nouveaux essais (erreurs réseau, 429, 5xx) |
| `ODATA_COMPANY_NAME` | | `FONDASOL` | Nom de société dans `@odata.context` |
| `PUBLIC_BASE_URL` | | *(déduit)* | URL publique utilisée dans `@odata.context` |
| `QUOTATION_STATES` | | `SIGNED,VALIDATED` | États de devis repris dans le bordereau |
| `LOOKUP_CACHE_TTL_SECONDS` | | `60` | Durée de cache d’une affaire consultée |
| `LOG_LEVEL` | | `INFO` | Niveau de journalisation |

Le service **refuse de démarrer** si le fichier est introuvable, si `API_SOCIETE` est invalide, ou si le hash n’est pas un hash Argon2 valide.

Pour générer un hash :

```powershell
.\.venv\Scripts\python.exe -m scripts.hash_password
```

---

## Tests

```powershell
python -m pytest -q
```

| Fichier | Couverture |
|---|---|
| `tests/test_contrat_smi.py` | Contrat SMI : routes, format NAV, multi-sociétés, isolation, Argon2, configuration, mode démo |
| `tests/test_api.py` | Format NAV champ par champ, OData, bordereau, cache, erreurs Akuiteo, concurrence |
| `tests/test_units.py` | Moteur de mapping, transformations, parseur `$filter` |

Les tests s’appuient sur un **faux Akuiteo** (`tests/conftest.py`) qui reproduit les réponses réelles observées sur fondasol-test : affaires, devis, fiches client, sociétés, erreurs 403 et 404. Ils n’appellent jamais le vrai Akuiteo.

Une intégration continue GitHub Actions (`.github/workflows/tests.yml`) lance les tests sous Linux et Windows, avec Python 3.12 et 3.13.

---

## Déploiement en production

Environnement cible : **VM Windows**, avec Nginx déjà en frontal de `n8n.fondasol.fr`.

### 1. Installer le service

```powershell
Set-Location E:\API_PUBLIC\0001_API_AKUITEO_to_SMI\akuiteo-smi-api
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
```

### 2. Créer les fichiers de configuration

```powershell
Copy-Item config\fondasol.env.example config\fondasol.env
Copy-Item config\enviroc.env.example  config\enviroc.env
Copy-Item config\senegal.env.example  config\senegal.env
```

Renseigner, dans chaque fichier, le hash (`API_PASSWORD_HASH`), le jeton Akuiteo et les codes société, avec **un mot de passe différent par société**. Vérifier ensuite :

```powershell
foreach ($s in 'fondasol','enviroc','senegal') {
  $env:API_CONFIG_FILE = "$PWD\config\$s.env"
  .\.venv\Scripts\python.exe -c "from app.config import get_settings; s=get_settings(); print('OK', s.api_societe, s.company_codes, 'docs=', s.api_docs)"
}
Remove-Item Env:API_CONFIG_FILE
```

### 3. Créer les services Windows (PowerShell administrateur)

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\Install-Services.ps1 -Nssm "C:\Outils\nssm\nssm-2.24\win64\nssm.exe"
Start-Service API_Akuiteo_SMI_fondasol, API_Akuiteo_SMI_enviroc, API_Akuiteo_SMI_senegal
```

Le script déduit le dossier d’installation de son propre emplacement, vérifie les prérequis et crée les services en démarrage manuel. Après la recette, passer en démarrage automatique :

```powershell
foreach ($s in 'fondasol','enviroc','senegal') {
  & "C:\Outils\nssm\nssm-2.24\win64\nssm.exe" set "API_Akuiteo_SMI_$s" Start SERVICE_AUTO_START
}
```

Avant la production, attribuer à chaque service **un compte de service dédié** (pas LocalSystem), avec des droits NTFS limités à son fichier `.env` et à son dossier `logs`.

### 4. Publier par Nginx

1. Copier `deploy/nginx/api_smi_proxy.conf` dans `C:\nginx\conf\`.
2. Insérer le contenu de `deploy/nginx/locations.conf` dans le bloc `server` du port 443, **avant** `location / {`.
3. Vérifier, puis redémarrer le service Nginx :

```powershell
Copy-Item C:\nginx\conf\nginx.conf "C:\nginx\conf\nginx.conf.bak-$(Get-Date -Format yyyyMMdd-HHmm)"
Set-Location C:\nginx
.\nginx.exe -t                                  # doit afficher « test is successful »
Restart-Service "nginx (serveur web n8n)"
```

Nginx étant lancé par NSSM sous LocalSystem, la commande `nginx -s reload` est refusée : il faut redémarrer le service (coupure de quelques secondes pour n8n).

### 5. Vérifier depuis l’extérieur

```
https://n8n.fondasol.fr/api/API_Akuiteo_SMI/fondasol/affaire/AVV.13T.01
https://n8n.fondasol.fr/api/API_Akuiteo_SMI/fondasol/bordereaux_prix/AVV.13T.01
```

### Pare-feu

| Port | Ouverture |
|---|---|
| 443 | Public (déjà ouvert pour n8n) |
| 8001 à 8003 | **Aucune** ouverture entrante : écoute locale uniquement |
| Sortie HTTPS vers `*.myakuiteo.com` | Requise |

---

## Exploitation et supervision

### Jobs Rundeck

| Job | Commande |
|---|---|
| Redémarrer une société | `scripts\Restart-Api.ps1 -Societe fondasol` |
| Vérifier le jeton Akuiteo | `scripts\Check-Akuiteo.ps1 -Societe fondasol` (mot de passe lu dans Key Storage via `RD_OPTION_API_PASSWORD`) |

`Restart-Api.ps1` renvoie le code 0 si le service est `Running` **et** si `/healthz` répond pour la bonne société, et 1 sinon.

### Journaux

- Fichiers : `logs\<societe>\stdout.log` et `stderr.log`, avec rotation à 10 Mo.
- Chaque appel est journalisé avec sa route, son code et sa durée, ainsi que la société Akuiteo trouvée. **Ni le mot de passe, ni l’en-tête `Authorization`, ni le jeton ne sont journalisés.**

Exemple :

```
INFO service : Affaire AVV.13T.01 trouvée dans la société FONDA en 298 ms
INFO service : Bordereau AVV.13T.01 (FONDA) : 8 devis, 137 lignes retenues en 223 ms
INFO service : GET /api/API_Akuiteo_SMI/fondasol/bordereaux_prix/AVV.13T.01 -> 200 en 900 ms
```

---

## Sécurité

| Mesure | Mise en œuvre |
|---|---|
| Transport | HTTPS de bout en bout côté client (certificat Nginx existant) |
| Authentification | Basic Auth, un compte par société, hash Argon2id, vérification même si l’identifiant est faux |
| Exposition | Services sur `127.0.0.1` uniquement ; `/healthz` non publié ; Swagger désactivé par défaut |
| Secrets | Fichiers `config\*.env` exclus de Git ; jeton Akuiteo distinct des comptes Basic |
| Configuration | Le service ne lit que son propre fichier ; échec immédiat si elle est invalide |
| Isolation des sociétés | Liste de sociétés par instance, contrôle d’appartenance de chaque affaire |
| Comptes Windows | Un compte de service dédié par instance, avec des droits minimaux (à mettre en place avant la production) |

Ne jamais versionner, envoyer par mail ou coller dans un outil de discussion un fichier `.env`, un jeton ou un mot de passe.

---

## Dépannage

| Symptôme | Cause probable | Solution |
|---|---|---|
| `502 Bad Gateway` (page Nginx) | Le service de la société n’est pas démarré | `Get-Service API_Akuiteo_SMI_*` puis `Start-Service …` |
| Page d’erreur n8n « Erreur 404 » | Les routes Nginx ne sont pas chargées | Vérifier `nginx -t`, puis redémarrer le service Nginx |
| `401` systématique | Hash ne correspondant pas au mot de passe | Régénérer le hash avec `scripts.hash_password` et redémarrer le service |
| `value: []` | Affaire absente des sociétés de l’instance, ou aucun devis retenu | Vérifier `AKUITEO_COMPANY_CODES` et les journaux (`introuvable`, `ignorée`) |
| `502` avec erreur Akuiteo 401 | Jeton Akuiteo expiré ou révoqué | Recréer un jeton et mettre à jour les fichiers `.env` |
| Requêtes bloquées (uvicorn lancé à la main) | Fenêtre PowerShell en mode « Sélection » | Appuyer sur Échap ; désactiver le mode d’édition rapide ; utiliser les services NSSM |
| `nginx -s reload` : `Access is denied` | Nginx lancé par NSSM sous LocalSystem | `Restart-Service "nginx (serveur web n8n)"` en administrateur |
| Noms de champs en français dans le navigateur | Traduction automatique de Chrome | « Afficher l’original », ou tester avec Postman |
| Le service refuse de démarrer | Configuration invalide | Lire `logs\<societe>\stderr.log` : le message indique la variable en cause |

---

## Points ouverts

- **Mapping de l’affaire** : 11 champs sans source Akuiteo identifiée (données personnalisées, coordonnées GPS, montants d’en-cours, coûts, facturé) et 16 à valider avec le métier.
- **Bordereau de prix** :
  - exclusion des lignes `ACOMPTE` ;
  - choix des devis retenus (signés, dernier devis…) ;
  - correspondance des codes de tâche `GT/IN/LB` avec `A/B/D` de NAV ;
  - unité de mesure ;
  - descriptions limitées à 100 caractères dans Akuiteo.
- **Droits du compte technique Akuiteo** : ajout des sociétés SENEG, RETFR et SCONS.
- **Production** : comptes de service Windows dédiés, jeton Akuiteo de production, démarrage automatique des services, jobs Rundeck.

---

*Projet interne Fondasol, équipe Data. Usage réservé.*
