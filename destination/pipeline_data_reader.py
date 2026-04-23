import csv
import os


class PipelineDataReader:
    """
    Legge i CSV prodotti da ADOExtractor e costruisce le strutture dati
    che GitHubSetter consuma per settare tutto su GitHub.

    Uso:
        # tutti i project dell'org
        reader = PipelineDataReader("data", "ClusterAzureIT")
        data = reader.build()

        # solo un project specifico
        reader = PipelineDataReader("data", "ClusterAzureIT", "Alpitour")
        data = reader.build()

    Strutture dati prodotte per ogni project:
    {
        "ClusterAzureIT": {
            "Alpitour": {
                "repos_per_prj":  Dict[str, List[str]],
                "repos_env":      Dict[str, List[str]],
                "repos_var":      Dict[str, List[Dict]],
                "repos_secrets":  Dict[str, List[Dict]],
            },
            "Rina": { ... }
        }
    }
    """

    def __init__(self, data_dir: str, org: str, project: str = None):
        """
        data_dir : cartella root dei CSV — es. "data"
        org      : nome organizzazione — es. "ClusterAzureIT"
        project  : nome progetto (opzionale) — es. "Alpitour"
                   se None legge tutti i project dell'org
        """
        self.data_dir = data_dir
        self.org = org
        self.project = project

    # ------------------------------------------------------------------
    # METODO PRINCIPALE
    # ------------------------------------------------------------------

    def build(self) -> dict:
        """
        Costruisce le strutture dati da tutti i project dell'org
        o solo dal project specificato.
        """
        result = {self.org: {}}

        if self.project:
            # legge solo il project specificato
            projects = [self.project]
        else:
            # scopre automaticamente tutti i project dell'org
            projects = self._discover_projects()

        for project in projects:
            print(f"\n[READ] {self.org}/{project}")
            project_data = self._build_project(project)
            result[self.org][project] = project_data

        return result

    # ------------------------------------------------------------------
    # METODI PRIVATI — DISCOVERY
    # ------------------------------------------------------------------

    def _discover_projects(self) -> list:
        """Scopre tutti i project disponibili nella cartella dell'org"""
        org_path = os.path.join(self.data_dir, self.org)
        if not os.path.exists(org_path):
            print(f"  [WARN] Cartella non trovata: {org_path}")
            return []

        projects = [
            d for d in os.listdir(org_path)
            if os.path.isdir(os.path.join(org_path, d))
        ]
        print(f"[DISCOVER] {self.org} — trovati {len(projects)} project: {projects}")
        return projects

    # ------------------------------------------------------------------
    # METODI PRIVATI — BUILD PROJECT
    # ------------------------------------------------------------------

    def _build_project(self, project: str) -> dict:
        """Costruisce le strutture dati per un singolo project"""
        project_dir = os.path.join(self.data_dir, self.org, project)

        pipelines    = self._read_csv(project_dir, "pipelines.csv")
        environments = self._read_csv(project_dir, "environments.csv")
        variables    = self._read_csv(project_dir, "variables.csv")
        secrets      = self._read_csv(project_dir, "secrets.csv")

        return {
            "repos_per_prj": self._build_repos_per_prj(project, pipelines),
            "repos_env":     self._build_repos_env(environments),
            "repos_var":     self._build_repos_var(variables),
            "repos_secrets": self._build_repos_secrets(secrets),
        }

    # ------------------------------------------------------------------
    # METODI PRIVATI — LETTURA CSV
    # ------------------------------------------------------------------

    def _read_csv(self, directory: str, filename: str) -> list:
        """Legge un CSV e restituisce lista di dizionari"""
        path = os.path.join(directory, filename)
        if not os.path.exists(path):
            print(f"  [WARN] {filename} non trovato in {directory}")
            return []

        rows = []
        with open(path, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f, delimiter="|")
            for row in reader:
                rows.append({k.strip(): v.strip() for k, v in row.items()})
        return rows

    # ------------------------------------------------------------------
    # METODI PRIVATI — COSTRUZIONE STRUTTURE DATI
    # ------------------------------------------------------------------

    def _build_repos_per_prj(self, project: str, pipelines: list) -> dict:
        """
        Costruisce la mappa project -> lista repo uniche.

        Esempio:
        {"Alpitour": ["VMSS", "BlueGreenDeployment"]}
        """
        repos = {project: []}
        for row in pipelines:
            repo = row.get("repo_name", "").strip()
            if not repo:
                continue
            if repo not in repos[project]:
                repos[project].append(repo)
        return repos

    def _build_repos_env(self, environments: list) -> dict:
        """
        Costruisce la mappa repo -> lista environments.

        Esempio:
        {"VMSS": ["QLT", "QLT_Approval"]}
        """
        result = {}
        for row in environments:
            repo = row.get("repo_name", "").strip()
            env = row.get("env_name", "").strip()
            if not repo or not env:
                continue
            if repo not in result:
                result[repo] = []
            if env not in result[repo]:
                result[repo].append(env)
        return result

    def _build_repos_var(self, variables: list) -> dict:
        """
        Costruisce la mappa repo -> lista variables.

        Esempio:
        {
            "VMSS": [
                {"name": "galleryImageDefinitionName", "value": "SpecializedImages", "level": "repo", "env_name": ""}
            ]
        }
        """
        result = {}
        for row in variables:
            repo = row.get("repo_name", "").strip()
            if not repo:
                continue

            var_name  = row.get("var_name", "").strip()
            var_value = row.get("var_value", "").strip()
            level     = row.get("level", "repo").strip()
            env_name  = row.get("env_name", "").strip()

            if not var_name:
                continue

            if repo not in result:
                result[repo] = []

            result[repo].append({
                "name":     var_name,
                "value":    var_value,
                "level":    level,
                "env_name": env_name,
            })

        return result

    def _build_repos_secrets(self, secrets: list) -> dict:
        """
        Costruisce la mappa repo -> lista secrets.

        Esempio:
        {
            "VMSS": [
                {"name": "AZURE_CREDENTIALS", "level": "repo", "env_name": ""}
            ]
        }
        """
        result = {}
        for row in secrets:
            repo = row.get("repo_name", "").strip()
            if not repo:
                continue

            secret_name = row.get("secret_name", "").strip()
            level       = row.get("level", "repo").strip()
            env_name    = row.get("env_name", "").strip()

            if not secret_name:
                continue

            if repo not in result:
                result[repo] = []

            result[repo].append({
                "name":     secret_name,
                "level":    level,
                "env_name": env_name,
            })

        return result