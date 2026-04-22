import os
import csv
from utils.api_client import APIClient
from dotenv import load_dotenv

load_dotenv()


class ADOExtractor:
    def __init__(self, token: str, org: str, project: str):
        self.org = org
        self.project = project

        self.client = APIClient(
            base_url="https://dev.azure.com", token=token, auth_type="basic"
        )

        self.data_dir = "data"
        os.makedirs(self.data_dir, exist_ok=True)

    def extract_all(self):
        pipelines = self._get_pipelines()

        env_rows = []
        var_rows = []
        secret_rows = []

        for p in pipelines:
            pid = p["pipeline_id"]

            env_rows += self._get_environments(pid)
            var_rows += self._get_variables(pid)
            secret_rows += self._get_secrets(pid)

        self._write_csv("pipelines.csv", pipelines)
        self._write_csv("environments.csv", env_rows)
        self._write_csv("variables.csv", var_rows)
        self._write_csv("secrets.csv", secret_rows)

    def _get_pipelines(self):
        url = f"{self.project}/_apis/pipelines?api-version=7.1"
        res = self.client.get(url)

        items = []
        if not res or "value" not in res:
            return items

        for p in res["value"]:
            items.append(
                {
                    "org": self.org,
                    "project": self.project,
                    "pipeline_id": p.get("id"),
                    "pipeline_name": p.get("name"),
                    "repo_name": self._repo_name(p),
                }
            )

        return items

    def _get_environments(self, pipeline_id):
        url = f"{self.project}/_apis/pipelines/{pipeline_id}/environments?api-version=7.1-preview.1"
        res = self.client.get(url)

        items = []
        if not res or "value" not in res:
            return items

        for e in res["value"]:
            items.append(
                {
                    "org": self.org,
                    "project": self.project,
                    "pipeline_id": pipeline_id,
                    "env_name": e.get("name"),
                }
            )

        return items

    def _get_variables(self, pipeline_id):
        url = f"{self.project}/_apis/pipelines/{pipeline_id}/variables?api-version=7.1-preview.1"
        res = self.client.get(url)

        items = []
        if not res or "variables" not in res:
            return items

        for name, var in res["variables"].items():
            items.append(
                {
                    "org": self.org,
                    "project": self.project,
                    "pipeline_id": pipeline_id,
                    "level": "repo",
                    "env_name": "",
                    "var_name": name,
                    "var_value": var.get("value"),
                }
            )

        return items

    def _get_secrets(self, pipeline_id):
        url = f"{self.project}/_apis/pipelines/{pipeline_id}/variables?api-version=7.1-preview.1"
        res = self.client.get(url)

        items = []
        if not res or "variables" not in res:
            return items

        for name, var in res["variables"].items():
            if var.get("isSecret"):
                items.append(
                    {
                        "org": self.org,
                        "project": self.project,
                        "pipeline_id": pipeline_id,
                        "level": "repo",
                        "env_name": "",
                        "secret_name": name,
                    }
                )

        return items

    def _repo_name(self, pipeline):
        try:
            return (
                pipeline.get("configuration", {}).get("repository", {}).get("name", "")
            )
        except:
            return ""

    def _write_csv(self, filename, rows):
        path = os.path.join(self.data_dir, filename)

        if not rows:
            return

        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0].keys(), delimiter="|")
            writer.writeheader()
            writer.writerows(rows)
