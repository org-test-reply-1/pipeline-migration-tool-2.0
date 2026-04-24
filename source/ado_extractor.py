import os
import csv
import yaml
import requests as req
from requests.auth import HTTPBasicAuth
from utils.api_client import APIClient
from dotenv import load_dotenv

load_dotenv()


class ADOExtractor:
    """
    Estrae pipeline, environments, variables e secrets da Azure DevOps
    e li scrive in CSV nella cartella data/{org}/{project}/

    Struttura CSV prodotta:
    - pipelines.csv    : pipeline_id | pipeline_name | repo_name | pipeline_type
    - environments.csv : repo_name | env_name
    - variables.csv    : repo_name | level | env_name | variable_group_id | variable_group_name | var_name | var_value | needs_review
    - secrets.csv      : repo_name | level | env_name | variable_group_id | variable_group_name | secret_name
    """

    def __init__(self, token: str, org: str, project: str):
        self.org = org
        self.project = project
        self.base_path = f"{self.org}/{self.project}"
        self.token = token

        self.client = APIClient(
            base_url="https://dev.azure.com",
            token=token,
            auth_type="basic",
        )

        self.data_dir = os.path.join("data", self.org, self.project)
        os.makedirs(self.data_dir, exist_ok=True)

        # mappa variable_group_name -> repo_name costruita durante estrazione pipeline
        self._vg_to_repo = {}

    # ------------------------------------------------------------------
    # METODO PRINCIPALE
    # ------------------------------------------------------------------

    def extract_all(self):
        print(f"\nEstrazione da: {self.org}/{self.project}")
        print(f"Output: {self.data_dir}")
        print("-" * 40)

        pipelines = self._get_pipelines()
        all_repos = self._get_all_repo_names(pipelines)
        env_rows = self._get_environments(all_repos)
        var_rows, secret_rows = self._get_variable_groups(all_repos)

        self._write_csv("pipelines.csv", pipelines,
            ["pipeline_id", "pipeline_name", "repo_name", "pipeline_type"])
        self._write_csv("environments.csv", env_rows,
            ["repo_name", "env_name"])
        self._write_csv("variables.csv", var_rows,
            ["repo_name", "level", "env_name", "variable_group_id", "variable_group_name", "var_name", "var_value", "needs_review"])
        self._write_csv("secrets.csv", secret_rows,
            ["repo_name", "level", "env_name", "variable_group_id", "variable_group_name", "secret_name"])

        needs_review_count = len([v for v in var_rows if v.get("needs_review") == "TRUE"])
        if needs_review_count:
            print(f"\n[ATTENZIONE] {needs_review_count} variables duplicate su tutte le repo — verificare repo_name nel CSV.")

    # ------------------------------------------------------------------
    # METODI PRIVATI — PAGINAZIONE
    # ------------------------------------------------------------------

    def _get_all_pages(self, url: str) -> list:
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

    # ------------------------------------------------------------------
    # METODI PRIVATI — PIPELINE
    # ------------------------------------------------------------------

    def _get_pipeline_type(self, process: dict) -> str:
        process_type = process.get("type")
        if process_type == 2:
            return "yaml"
        elif process_type == 1:
            return "classic"
        return "unknown"

    def _get_repo_name_from_id(self, repo_id: str) -> str:
        if not repo_id:
            return ""
        url = f"{self.org}/{self.project}/_apis/git/repositories/{repo_id}?api-version=7.1"
        res = self.client.get(url)
        if not res:
            return ""
        return res.get("name", "")

    def _get_repo_name(self, detail: dict) -> str:
        repo = detail.get("repository", {})
        if repo.get("name"):
            return repo.get("name", "")
        config = detail.get("configuration", {})
        repo_id = config.get("repository", {}).get("id", "")
        if repo_id:
            return self._get_repo_name_from_id(repo_id)
        return ""

    def _get_yaml_content(self, repo_id: str, yaml_path: str) -> str:
        if not repo_id or not yaml_path:
            return ""
        url = (
            f"https://dev.azure.com/{self.org}/{self.project}"
            f"/_apis/git/repositories/{repo_id}/items"
            f"?path={yaml_path}&api-version=7.1"
        )
        try:
            res = req.get(
                url,
                auth=HTTPBasicAuth("", self.token),
                headers={"Accept": "text/plain"},
                verify=False,
                timeout=30
            )
            if res.status_code == 200:
                return res.text
        except Exception as e:
            print(f"  [WARN] Errore lettura YAML {yaml_path}: {e}")
        return ""

    def _get_yaml_variable_groups(self, repo_id: str, yaml_path: str) -> list:
        """Metodo 1 — cerca variable groups nel file YAML"""
        content = self._get_yaml_content(repo_id, yaml_path)
        if not content:
            return []

        groups = []
        try:
            parsed = yaml.safe_load(content)
            if not isinstance(parsed, dict):
                return []
            variables = parsed.get("variables", [])
            if isinstance(variables, list):
                for v in variables:
                    if isinstance(v, dict) and "group" in v:
                        groups.append(v["group"])
        except Exception:
            for line in content.splitlines():
                stripped = line.strip()
                if stripped.startswith("- group:"):
                    group_name = stripped.replace("- group:", "").strip()
                    if group_name:
                        groups.append(group_name)
        return groups

    def _get_definition_variable_groups(self, pipeline_id: int) -> list:
        """Metodo 2 — cerca variable groups nella definizione della pipeline"""
        url = f"{self.base_path}/_apis/build/definitions/{pipeline_id}?api-version=7.1"
        detail = self.client.get(url) or {}
        return [vg.get("name", "") for vg in detail.get("variableGroups", [])]

    def _get_inline_variables(self, detail: dict, repo_name: str) -> list:
        """
        Estrae le variabili inline definite direttamente nella pipeline.
        Skippa system.debug e variabili senza valore.
        """
        rows = []
        variables = detail.get("variables", {})
        for name, v in variables.items():
            # skippa variabili di sistema
            if name.startswith("system."):
                continue
            value = v.get("value", "")
            is_secret = v.get("isSecret", False)

            if is_secret:
                continue  # i secrets inline li gestiamo separatamente

            if not value:
                continue

            rows.append({
                "repo_name": repo_name,
                "level": "repo",
                "env_name": "",
                "variable_group_id": "",
                "variable_group_name": "inline",
                "var_name": name,
                "var_value": value.strip('"'),
                "needs_review": "FALSE",
            })
        return rows

    def _get_all_repo_names(self, pipelines: list) -> list:
        """Restituisce tutte le repo uniche del progetto"""
        return list({p["repo_name"] for p in pipelines if p.get("repo_name")})

    def _get_pipelines(self) -> list:
        print("[1/4] Estrazione pipeline...")
        url = f"{self.base_path}/_apis/pipelines?api-version=7.1"
        raw = self._get_all_pages(url)

        items = []
        self._inline_vars = []  # accumula variabili inline di tutte le pipeline

        for p in raw:
            pipeline_id = p.get("id")

            detail_url = f"{self.base_path}/_apis/build/definitions/{pipeline_id}?api-version=7.1"
            detail = self.client.get(detail_url) or {}

            process = detail.get("process", {})
            pipeline_type = self._get_pipeline_type(process)
            repo_name = self._get_repo_name(detail)

            # Metodo 1 — cerca nel YAML
            if pipeline_type == "yaml":
                yaml_path = process.get("yamlFilename", "")
                repo_id = detail.get("repository", {}).get("id", "")
                if yaml_path and repo_id:
                    groups = self._get_yaml_variable_groups(repo_id, yaml_path)
                    for g in groups:
                        if g not in self._vg_to_repo:
                            self._vg_to_repo[g] = repo_name

            # Metodo 2 — cerca nella definizione
            def_groups = self._get_definition_variable_groups(pipeline_id)
            for g in def_groups:
                if g not in self._vg_to_repo:
                    self._vg_to_repo[g] = repo_name

            # variabili inline della pipeline
            inline = self._get_inline_variables(detail, repo_name)
            self._inline_vars.extend(inline)

            items.append({
                "pipeline_id": pipeline_id,
                "pipeline_name": p.get("name"),
                "repo_name": repo_name,
                "pipeline_type": pipeline_type,
            })

        return items

    # ------------------------------------------------------------------
    # METODI PRIVATI — ENVIRONMENTS
    # ------------------------------------------------------------------

    def _get_environments(self, all_repos: list) -> list:
        """
        Estrae tutti gli environments e li duplica su tutte le repo del progetto.
        ADO non collega direttamente environments a repo.
        """
        print("[2/4] Estrazione environments...")
        url = f"{self.base_path}/_apis/distributedtask/environments?api-version=7.1"
        raw = self._get_all_pages(url)

        items = []
        target_repos = all_repos if all_repos else [""]

        for e in raw:
            env_name = e.get("name")
            for repo in target_repos:
                items.append({
                    "repo_name": repo,
                    "env_name": env_name,
                })

        return items

    # ------------------------------------------------------------------
    # METODI PRIVATI — VARIABLE GROUPS
    # ------------------------------------------------------------------

    def _get_variable_groups(self, all_repos: list) -> tuple:
        print("[3/4] Estrazione variables e secrets...")

        url = f"{self.base_path}/_apis/distributedtask/variablegroups?api-version=7.1"
        raw = self._get_all_pages(url)

        vars_ = []
        secrets = []

        for vg in raw:
            vg_id = vg.get("id")
            vg_name = vg.get("name", "")

            vg_type = vg.get("type", "Vsts")
            level = "organization" if vg_type == "AzureKeyVault" else "repo"

            repo_name = self._vg_to_repo.get(vg_name, "")
            needs_review = repo_name == ""

            target_repos = all_repos if needs_review else [repo_name]

            for name, v in vg.get("variables", {}).items():
                for target_repo in target_repos:
                    base = {
                        "repo_name": target_repo,
                        "level": level,
                        "env_name": "",
                        "variable_group_id": vg_id,
                        "variable_group_name": vg_name,
                    }

                    if v.get("isSecret"):
                        secrets.append({**base, "secret_name": name})
                    else:
                        vars_.append({
                            **base,
                            "var_name": name,
                            "var_value": v.get("value", "").strip('"'),
                            "needs_review": "TRUE" if needs_review else "FALSE",
                        })

        # aggiungi le variabili inline estratte durante _get_pipelines
        vars_.extend(getattr(self, "_inline_vars", []))

        return vars_, secrets

    # ------------------------------------------------------------------
    # METODO PRIVATO — SCRITTURA CSV
    # ------------------------------------------------------------------

    def _write_csv(self, filename: str, rows: list, keys: list):
        path = os.path.join(self.data_dir, filename)

        if not rows:
            print(f"  [SKIP] {filename} — nessun dato")
            with open(path, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=keys, delimiter="|")
                writer.writeheader()
            return

        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=keys, delimiter="|", extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)

        print(f"  [OK] {filename} — {len(rows)} righe -> {path}")