import os
import csv
import requests
from requests.auth import HTTPBasicAuth
from dotenv import load_dotenv

load_dotenv()


class BitbucketExtractor:
    def __init__(self):
        self.workspace = os.getenv("BITBUCKET_WORKSPACE")
        self.username = os.getenv("BITBUCKET_USER")
        self.token = os.getenv("BITBUCKET_TOKEN")

        self.auth = HTTPBasicAuth(self.username, self.token)
        self.base_url = "https://api.bitbucket.org/2.0"

        self.output_dir = os.path.join("data", "bitbucket", self.workspace)
        os.makedirs(self.output_dir, exist_ok=True)

    def extract_all(self):
        repos = self._get_repos()

        rows = []

        for repo in repos:
            repo_name = repo["slug"]

            files = self._list_files(repo_name)

            for f in files:
                path = f.get("path", "")

                if "Jenkinsfile" in path or path.endswith(".groovy"):
                    content = self._get_file(repo_name, path)

                    rows.append(
                        {
                            "workspace": self.workspace,
                            "repo_name": repo_name,
                            "file_path": path,
                            "pipeline_type": self._detect_type(content),
                        }
                    )

        self._write_csv("pipelines.csv", rows)

    def _get_repos(self):
        url = f"{self.base_url}/repositories/{self.workspace}"
        repos = []

        while url:
            res = requests.get(url, auth=self.auth)
            data = res.json()

            repos.extend(data.get("values", []))
            url = data.get("next")

        return repos

    def _list_files(self, repo_slug):
        url = f"{self.base_url}/repositories/{self.workspace}/{repo_slug}/src"

        res = requests.get(url, auth=self.auth)
        data = res.json()

        return data.get("values", [])

    def _get_file(self, repo_slug, path):
        url = (
            f"{self.base_url}/repositories/{self.workspace}/{repo_slug}/src/HEAD/{path}"
        )
        res = requests.get(url, auth=self.auth)
        return res.text

    def _detect_type(self, content):
        if not content:
            return "unknown"

        if "pipeline" in content:
            return "declarative"
        if "make" in content:
            return "makefile-driven"
        if "withFolderProperties" in content:
            return "folder-driven"

        return "unknown"

    def _write_csv(self, filename, rows):
        path = os.path.join(self.output_dir, filename)

        if not rows:
            with open(path, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(
                    f,
                    fieldnames=["workspace", "repo_name", "file_path", "pipeline_type"],
                    delimiter="|",
                )
                writer.writeheader()
            return

        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(
                f,
                fieldnames=["workspace", "repo_name", "file_path", "pipeline_type"],
                delimiter="|",
                extrasaction="ignore",
            )
            writer.writeheader()
            writer.writerows(rows)
