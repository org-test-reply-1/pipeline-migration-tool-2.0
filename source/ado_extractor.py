import os
import csv
from utils.api_client import APIClient
from dotenv import load_dotenv

load_dotenv()


class ADOExtractor:
    def __init__(self, token: str, org: str, project: str):
        self.org = org
        self.project = project

        self.base_path = f"{self.org}/{self.project}"

        self.client = APIClient(
            base_url="https://dev.azure.com",
            token=token,
            auth_type="basic",
        )

        self.data_dir = "data"
        os.makedirs(self.data_dir, exist_ok=True)

    def extract_all(self):
        pipelines = self._get_pipelines()

        env_rows = self._get_environments()
        var_rows, secret_rows = self._get_variable_groups()

        self._write_csv("pipelines.csv", pipelines)
        self._write_csv("environments.csv", env_rows)
        self._write_csv("variables.csv", var_rows)
        self._write_csv("secrets.csv", secret_rows)

    def _get_pipelines(self):
        url = f"{self.base_path}/_apis/pipelines?api-version=7.1"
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
                    "repo_name": "",
                }
            )

        return items

    def _get_environments(self):
        url = f"{self.base_path}/_apis/distributedtask/environments?api-version=7.1"
        res = self.client.get(url)

        items = []
        if not res or "value" not in res:
            return items

        for e in res["value"]:
            items.append(
                {
                    "org": self.org,
                    "project": self.project,
                    "pipeline_id": "",
                    "env_name": e.get("name"),
                }
            )

        return items

    def _get_variable_groups(self):
        url = f"{self.base_path}/_apis/distributedtask/variablegroups?api-version=7.1"
        res = self.client.get(url)

        vars_ = []
        secrets = []

        if not res or "value" not in res:
            return vars_, secrets

        for vg in res["value"]:
            for name, v in vg.get("variables", {}).items():
                base = {
                    "org": self.org,
                    "project": self.project,
                    "pipeline_id": "",
                    "env_name": "",
                }

                if v.get("isSecret"):
                    secrets.append(
                        {
                            **base,
                            "secret_name": name,
                        }
                    )
                else:
                    vars_.append(
                        {
                            **base,
                            "var_name": name,
                            "var_value": v.get("value"),
                            "level": "repo",
                        }
                    )

        return vars_, secrets

    def _write_csv(self, filename, rows):
        path = os.path.join(self.data_dir, filename)

        if not rows:
            return

        if filename == "pipelines.csv":
            keys = ["org", "project", "pipeline_id", "pipeline_name", "repo_name"]

        elif filename == "environments.csv":
            keys = ["env_name", "org", "project", "pipeline_id"]

        elif filename == "variables.csv":
            keys = [
                "org",
                "project",
                "pipeline_id",
                "env_name",
                "var_name",
                "var_value",
                "level",
            ]

        elif filename == "secrets.csv":
            keys = ["org", "project", "pipeline_id", "env_name", "secret_name"]

        else:
            keys = sorted({k for r in rows for k in r.keys()})

        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=keys, delimiter="|")
            writer.writeheader()
            writer.writerows(rows)
