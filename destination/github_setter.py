import re
import os
from utils.api_client import APIClient
from dotenv import load_dotenv

load_dotenv()


class GitHubSetter:

    def __init__(self, token: str, org: str):
        self.org = org
        self.client = APIClient(
            base_url="https://api.github.com",
            token=token,
            auth_type="bearer"
        )
        print(f"[GitHubSetter] Inizializzato per org: {self.org}")

    # ------------------------------------------------------------------
    # METODI PRIVATI
    # ------------------------------------------------------------------

    def _normalize_repo_name(self, name: str) -> str:
        """
        Normalizza il nome della repo per GitHub.
        GitHub non accetta spazi e caratteri speciali.
        Es. 'VMSS - Infrastructure' -> 'vmss-infrastructure'
        """
        name = name.lower()
        name = re.sub(r'[^a-z0-9-]', '-', name)  # sostituisce tutto tranne lettere, numeri e trattini
        name = re.sub(r'-+', '-', name)            # rimuove trattini multipli consecutivi
        name = name.strip('-')                     # rimuove trattini iniziali e finali
        return name

    # ------------------------------------------------------------------
    # METODI PUBBLICI
    # ------------------------------------------------------------------

    def create_repo(self, repo_name: str, visibility: str = "private"):
        repo_name = self._normalize_repo_name(repo_name)
        print(f"\n[CREATE REPO] {repo_name}")
        self.client.post(f"orgs/{self.org}/repos", {
            "name": repo_name,
            "private": visibility == "private",
            "auto_init": True
        })

    def create_environment(self, repo: str, env_name: str):
        repo = self._normalize_repo_name(repo)
        print(f"[CREATE ENV] {env_name}")
        self.client.put(f"repos/{self.org}/{repo}/environments/{env_name}")

    def create_repo_variable(self, repo: str, name: str, value: str):
        repo = self._normalize_repo_name(repo)
        print(f"[CREATE VAR - repo] {name} = {value}")
        self.client.post(f"repos/{self.org}/{repo}/actions/variables", {
            "name": name,
            "value": value
        })

    def create_env_variable(self, repo: str, env_name: str, name: str, value: str):
        repo = self._normalize_repo_name(repo)
        print(f"[CREATE VAR - env:{env_name}] {name} = {value}")
        self.client.post(f"repos/{self.org}/{repo}/environments/{env_name}/variables", {
            "name": name,
            "value": value
        })

    def set_all(self, data: dict):
        print(f"\n{'='*60}")
        print(f"Migrazione: {data['pipeline']['name']}")
        print(f"{'='*60}")

        repo = data["repo"]["name"]

        # crea environments
        print("\n--- ENVIRONMENTS ---")
        for env in data["environments"]:
            self.create_environment(repo, env)

        # crea variables repo
        print("\n--- VARIABLES REPO ---")
        for var in data["variables"]["repo"]:
            self.create_repo_variable(repo, var["name"], var["value"])

        # crea variables environment
        print("\n--- VARIABLES ENVIRONMENT ---")
        for var in data["variables"]["environment"]:
            self.create_env_variable(repo, var["environment"], var["name"], var["value"])

        # secrets - solo log per ora
        print("\n--- SECRETS ---")
        for secret in data["secrets"]["repo"]:
            print(f"[SKIP] Secret {secret['name']} - inserire manualmente dalla UI")

        print(f"\n{'='*60}")
        print("Migrazione completata!")
        print(f"{'='*60}")