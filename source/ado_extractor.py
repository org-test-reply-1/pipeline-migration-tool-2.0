import os
import csv
from utils.api_client import APIClient
from dotenv import load_dotenv

load_dotenv()


class ADOExtractor:
    """
    Estrae pipeline, environments, variables e secrets da Azure DevOps
    e li scrive in CSV nella cartella data/{org}/{project}/
    """

    def __init__(self, token: str, org: str, project: str):
        self.org = org
        self.project = project
        self.base_path = f"{self.org}/{self.project}"

        self.client = APIClient(
            base_url="https://dev.azure.com",
            token=token,
            auth_type="basic",
        )

        # cartella per org e project — es. data/ClusterAzureIT/ALPITOUR/
        self.data_dir = os.path.join("data", self.org, self.project)
        os.makedirs(self.data_dir, exist_ok=True)

    # ------------------------------------------------------------------
    # METODO PRINCIPALE
    # ------------------------------------------------------------------

    def extract_all(self):
        """Estrae tutto e scrive i 4 CSV"""
        print(f"\nEstrazione da: {self.org}/{self.project}")
        print(f"Output: {self.data_dir}")
        print("-" * 40)

        pipelines = self._get_pipelines()
        env_rows = self._get_environments()
        var_rows, secret_rows = self._get_variable_groups()

        self._write_csv("pipelines.csv", pipelines,
            ["project", "pipeline_id", "pipeline_name", "repo_name"])
        self._write_csv("environments.csv", env_rows,
            ["project", "repo_name", "env_name"])
        self._write_csv("variables.csv", var_rows,
            ["project", "repo_name", "level", "env_name", "var_name", "var_value"])
        self._write_csv("secrets.csv", secret_rows,
            ["project", "repo_name", "level", "env_name", "secret_name"])

    # ------------------------------------------------------------------
    # METODI PRIVATI — ESTRAZIONE
    # ------------------------------------------------------------------

    def _get_all_pages(self, url: str) -> list:
        """Itera le pagine ADO tramite continuationToken"""
        items = []
        while True:
            res = self.client.get(url)
            if not res or "value" not in res:
                break
            items += res["value"]
            continuation = res.get("continuationToken")
            if not continuation:
                break
            separator = "&" if "?" in url else "?"
            url = f"{url}{separator}continuationToken={continuation}"
        return items

    def _get_repo_name_from_id(self, repo_id: str) -> str:
        """Recupera il nome della repo dal suo ID tramite git/repositories"""
        if not repo_id:
            return ""
        url = f"{self.org}/{self.project}/_apis/git/repositories/{repo_id}?api-version=7.1"
        res = self.client.get(url)
        if not res:
            return ""
        return res.get("name", "")

    def _get_repo_name(self, pipeline_detail: dict) -> str:
        """
        Estrae il nome della repo da una pipeline.
        Gestisce sia pipeline YAML che pipeline classic (designer).
        """
        config = pipeline_detail.get("configuration", {})
        config_type = config.get("type", "")

        # Pipeline YAML — repository ha solo id, serve una seconda chiamata
        if config_type == "yaml":
            repo_id = config.get("repository", {}).get("id", "")
            return self._get_repo_name_from_id(repo_id)

        # Pipeline classic (designer) — nome diretto
        if config_type == "designerJson":
            return config.get("designerJson", {}).get("repository", {}).get("name", "")

        # Fallback — prova entrambi
        repo_id = config.get("repository", {}).get("id", "")
        if repo_id:
            return self._get_repo_name_from_id(repo_id)

        return config.get("designerJson", {}).get("repository", {}).get("name", "")

    def _get_pipelines(self) -> list:
        """Estrae tutte le pipeline con la repo collegata"""
        print("[1/4] Estrazione pipeline...")
        url = f"{self.base_path}/_apis/pipelines?api-version=7.1"
        raw = self._get_all_pages(url)

        items = []
        for p in raw:
            pipeline_id = p.get("id")

            # seconda chiamata per il dettaglio della pipeline
            detail_url = f"{self.base_path}/_apis/pipelines/{pipeline_id}?api-version=7.1"
            detail = self.client.get(detail_url) or {}
            repo_name = self._get_repo_name(detail)

            items.append({
                "project": self.project,
                "pipeline_id": pipeline_id,
                "pipeline_name": p.get("name"),
                "repo_name": repo_name,
            })
        return items

    def _get_environments(self) -> list:
        """Estrae tutti gli environments"""
        print("[2/4] Estrazione environments...")
        url = f"{self.base_path}/_apis/distributedtask/environments?api-version=7.1"
        raw = self._get_all_pages(url)

        items = []
        for e in raw:
            items.append({
                "project": self.project,
                "repo_name": "",  # ADO non collega direttamente env a repo
                "env_name": e.get("name"),
            })
        return items

    def _get_variable_groups(self) -> tuple:
        """Estrae variables e secrets dai variable groups"""
        print("[3/4] Estrazione variables e secrets...")
        url = f"{self.base_path}/_apis/distributedtask/variablegroups?api-version=7.1"
        raw = self._get_all_pages(url)

        vars_ = []
        secrets = []

        for vg in raw:
            # determina il level in base al tipo di variable group
            vg_type = vg.get("type", "Vsts")
            if vg_type == "AzureKeyVault":
                level = "organization"
            else:
                level = "repo"

            for name, v in vg.get("variables", {}).items():
                base = {
                    "project": self.project,
                    "repo_name": "",
                    "level": level,
                    "env_name": "",
                }

                if v.get("isSecret"):
                    secrets.append({
                        **base,
                        "secret_name": name,
                    })
                else:
                    vars_.append({
                        **base,
                        "var_name": name,
                        "var_value": v.get("value", ""),
                    })

        return vars_, secrets

    # ------------------------------------------------------------------
    # METODO PRIVATO — SCRITTURA CSV
    # ------------------------------------------------------------------

    def _write_csv(self, filename: str, rows: list, keys: list):
        """Scrive un CSV con le colonne specificate"""
        path = os.path.join(self.data_dir, filename)

        if not rows:
            print(f"  [SKIP] {filename} — nessun dato")
            # crea file vuoto con solo header
            with open(path, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=keys, delimiter="|")
                writer.writeheader()
            return

        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=keys, delimiter="|", extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)

        print(f"  [OK] {filename} — {len(rows)} righe -> {path}")