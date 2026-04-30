# pipeline-migration-tool

Tool CLI per l'estrazione e la migrazione di pipeline CI/CD da sistemi legacy (Azure DevOps, Jenkins, Bitbucket) verso GitHub Actions.

---

## Panoramica

Il tool automatizza la fase di discovery e mapping necessaria per migrare infrastrutture CI/CD complesse su GitHub Actions. Dato un workspace Bitbucket o un'istanza Jenkins, analizza tutte le pipeline Groovy, le classifica nel modello GitHub Actions e produce un mapping pronto per il provisioning.

Supporta tre sorgenti:
- **Bitbucket + Jenkins (JCasC)** — analisi approfondita di Jenkinsfile, shared library Groovy e configurazioni ambiente
- **Jenkins REST API** — discovery di job, credenziali, plugin, nodi e configurazione JCasC
- **Azure DevOps** — estrazione di pipeline, environments, variable groups e secrets

---

## Architettura

```
Source (lettura)          →  data/ (output locale)     →  Destination (scrittura)
─────────────────────────────────────────────────────────────────────────────────
Bitbucket API                data/bitbucket/{ws}/          GitHub API
Jenkins REST API      →      data/jenkins/{host}/    →     Org / Repo / Env / Vars
Azure DevOps API             data/{org}/{project}/
```

Il flusso è volutamente separato in tre fasi: prima si estrae tutto in locale, poi si analizza/rivede il mapping, infine si esegue il provisioning su GitHub.

---

## Struttura del progetto

```
pipeline-migration-tool/
├── main.py                          # Entry point CLI (argparse)
├── requirements.txt
├── .env                             # Credenziali (non committato)
│
├── source/
│   ├── bitbucket_extractor.py       # Analisi Bitbucket + JCasC + classificazione
│   ├── jenkins_extractor.py         # Discovery Jenkins REST API
│   ├── ado_extractor.py             # Estrazione Azure DevOps
│   ├── test_ado_extractor.py        # Script di test manuale ADO
│   └── test_api_client.py           # Script di test manuale API client
│
├── destination/
│   ├── github_setter.py             # Provisioning GitHub (repo, env, variabili)
│   └── pipeline_data_reader.py
│
├── utils/
│   └── api_client.py                # HTTP client con retry, rate limit, auth
│
├── tests/
│   ├── test_bitbucket_extractor.py
│   ├── test_jenkins_extractor.py
│   ├── test_github_setter.py
│   └── test_api_client.py
│
└── data/                            # Output generato (non committato)
    ├── bitbucket/{workspace}/
    ├── jenkins/{host}/
    └── {org}/{project}/
```

---

## Installazione

```bash
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env            # poi compila le variabili
```

---

## Configurazione .env

```dotenv
# GitHub
GITHUB_TOKEN=           # Personal access token (scopes: repo, admin:org)
GITHUB_ORG=

# Azure DevOps
ADO_TOKEN=...                   # PAT (scopes: Build, Release, Packaging)
ADO_ORG=
ADO_PROJECT=

# Bitbucket
BITBUCKET_WORKSPACE=
BITBUCKET_USER=
BITBUCKET_TOKEN=...             # App password (non password account)

# Jenkins
JENKINS_URL=
JENKINS_USER=
JENKINS_TOKEN=...               # API token (non password)
```

---

## Utilizzo

### Analisi Bitbucket

Scarica e analizza tutte le pipeline Groovy del workspace, legge le configurazioni JCasC e produce il mapping GitHub Actions.

```bash
python main.py bitbucket --workspace luxottica_rona
```

Output: `data/bitbucket/luxottica_rona/`

---

### Discovery Jenkins

Esplora l'istanza Jenkins via REST API: elenca job, credenziali, plugin, nodi e configurazione JCasC.

```bash
python main.py jenkins --url https://jenkins-vde-eu.luxgroup.net
```

Se `--url` è omesso, usa `JENKINS_URL` dal `.env`.

Output: `data/jenkins/jenkins-vde-eu.luxgroup.net/`

---

### Estrazione Azure DevOps

Estrae pipeline, environments, variable groups e secrets dal progetto ADO specificato.

```bash
python main.py ado --org luxottica --project VDE
```

Se `--org` / `--project` sono omessi, usa `ADO_ORG` / `ADO_PROJECT` dal `.env`.

Output: `data/luxottica/VDE/`

---

## Output prodotti

### `discovery_result.json`

Analisi completa: inventory di tutte le pipeline con classificazione, stage sequences, chiamate Groovy, mapping credenziali, configurazioni JCasC e ambienti. Utile per ispezione manuale e debug.

### `github_mapping.json`

Mapping strutturato pronto per il provisioning:
- `composite_actions` — lista dei Composite Action con inputs/outputs suggeriti
- `reusable_workflows` — lista dei Reusable Workflow con parametri
- `workflows` — pipeline standard
- `environments` — GitHub Environments con variabili, secrets e runner

### `github_mapping.csv`

Versione piatta del mapping per analisi in Excel/Google Sheets. Una riga per pipeline con colonne: `source` (path Groovy originale), `app_repo` (repository GitHub di destinazione), `type` (composite_action / reusable_workflow / workflow), `target` (path GitHub Actions), `domain` (hclcommerce / apim / operations / platform / shared-library), `has_qa_approval`, `uses_kubernetes`, `uses_azure`, `notification_type`.

### `cache_index.json`

Indice locale dei file Bitbucket scaricati, indicizzati per path + commit hash. Permette di saltare i file invariati nelle esecuzioni successive e di rilevare modifiche incrementali.

---

## Classificazione pipeline

Ogni file Groovy viene classificato in uno dei tre tipi GitHub Actions in base a cinque regole applicate in ordine di priorità:

1. **Percorso `sharedlib/vars/`** — i file nella cartella `vars/` della shared library sono per definizione Composite Action (espongono una funzione `call()` riutilizzabile).

2. **Firma `def call()`** — la presenza della funzione `def call()` indica un callable step, classificato come Composite Action indipendentemente dalla posizione.

3. **Chiamate inline ≥ 3** — se una funzione Groovy viene richiamata inline in 3 o più pipeline distinte, è considerata sufficientemente condivisa da diventare Composite Action.

4. **Sequenza di stage identica in ≥ 3 pipeline** — quando la stessa sequenza di 2+ stage si ripete in almeno 3 pipeline diverse, quelle pipeline vengono raggruppate in un Reusable Workflow parametrizzato.

5. **Tutto il resto** — pipeline autonome senza pattern condivisi diventano Workflow GitHub Actions standard.

La motivazione della classificazione è sempre inclusa nel campo `reason` dell'output.

---

## Modello di destinazione GitHub Actions

La migrazione adotta un modello a tre livelli:

```
GitHub Organization
├── platform-actions/               # Repository dei Composite Actions
│   └── .github/actions/
│       ├── build-java/             # un'action per ogni shared lib step
│       ├── deploy-k8s/
│       └── ...
│
├── platform-workflows/             # Repository dei Reusable Workflows
│   └── .github/workflows/
│       ├── java-build-deploy.yml   # un workflow per ogni pattern ricorrente
│       ├── node-ci.yml
│       └── ...
│
└── {repo-applicativo}/             # Repository applicativi
    └── .github/workflows/
        └── ci.yml                  # chiama i reusable workflow o le action
```

Ogni GitHub Environment (es. `dev`, `staging`, `prod`) contiene:
- Variabili di ambiente (da `environment.yaml` JCasC)
- Secrets (da `credentials.yaml` JCasC — provisioning manuale per sicurezza)
- Runner label (`self-hosted`, `k8s`, o runner dedicato)
- Protection rules (approval richiesto per ambienti produttivi)

---

## Risultati discovery VDE Luxottica

Discovery eseguita sul workspace `luxottica_rona` / istanza `jenkins-vde-eu.luxgroup.net`:

| Categoria              | Valore |
|------------------------|--------|
| Pipeline totali        | 216    |
| Composite Actions      | 10     |
| Reusable Workflows     | 27     |
| Workflow standard      | 179    |
| GitHub Environments    | 5      |
| Credenziali Jenkins    | 35     |
| Variabili di ambiente  | 113    |
