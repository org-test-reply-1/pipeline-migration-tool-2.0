import os
import json
import csv
import re
import time
import urllib3
import requests
import yaml
from collections import Counter
from requests.auth import HTTPBasicAuth
from dotenv import load_dotenv

load_dotenv()
urllib3.disable_warnings()


class BitbucketExtractor:
    """
    Estrae da Bitbucket tutte le informazioni necessarie per la migrazione.

    Analizza due repository:
    - ops-code-n1   : Jenkinsfile/Groovy + shared library
    - ops-config-vde: configurazioni ambienti + jcasc (variabili, credenziali, runner)

    File JCasC letti da ops-config-vde/jenkins/jcasc/:
    - environment.yaml  → variabili globali Jenkins → GitHub Environment variables
    - credentials.yaml  → credenziali con valori   → GitHub Secrets
    - sharedlib.yaml    → configurazione shared lib → conferma Composite Actions
    - casc.yaml         → runner K8s               → self-hosted runner config

    File pipeline letti da ops-config-vde/jenkins/:
    - jenkins-jobs.yaml → folder properties per ambiente → GitHub Environment overrides

    Classificazione GitHub Actions:
    - Composite Action  : sharedlib/vars/ OPPURE def call() OPPURE chiamato 3+ volte
    - Reusable Workflow : stessa sequenza 2+ stage in 3+ pipeline
    - Workflow normale  : tutto il resto

    Output:
    - data/bitbucket/{workspace}/discovery_result.json  → analisi completa
    - data/bitbucket/{workspace}/github_mapping.json    → mapping pulito per GitHub
    """

    BASE_URL = "https://api.bitbucket.org/2.0"
    GROOVY_EXTENSIONS = {".groovy", ".Jenkinsfile"}
    CONFIG_EXTENSIONS = {".yaml", ".yml", ".json", ".env", ".properties"}
    SLEEP_BETWEEN_CALLS = 0.3

    # file JCasC da leggere
    JCASC_FILES = [
        "jenkins/jcasc/environment.yaml",
        "jenkins/jcasc/credentials.yaml",
        "jenkins/jcasc/sharedlib.yaml",
        "jenkins/jcasc/casc.yaml",
        "jenkins/jenkins-jobs.yaml",
    ]

    def __init__(self, workspace: str, user: str, token: str):
        self.workspace = workspace
        self.auth = HTTPBasicAuth(user, token)
        self.data_dir = os.path.join("data", "bitbucket", workspace)
        os.makedirs(self.data_dir, exist_ok=True)
        self.cache_index_path = os.path.join(self.data_dir, "cache_index.json")
        self.cache_index = self._load_cache_index()

    def _load_cache_index(self) -> dict:
        if os.path.exists(self.cache_index_path):
            try:
                with open(self.cache_index_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                return {}
        return {}

    def _save_cache_index(self):
        with open(self.cache_index_path, "w", encoding="utf-8") as f:
            json.dump(self.cache_index, f, indent=2)

    # ------------------------------------------------------------------
    # METODO PRINCIPALE
    # ------------------------------------------------------------------

    def extract_all(self):
        print(f"\nDiscovery Bitbucket: {self.workspace}")
        print(f"Output: {self.data_dir}")
        print("-" * 50)

        result = {
            "source": "bitbucket",
            "workspace": self.workspace,
            "repos": {},
            "pipeline_inventory": [],
            "shared_library": {},
            "pattern_analysis": {},
            "environment_config": {},
            "jcasc": {},
            "github_environments": {},
        }

        print("\n[1/3] Analisi ops-code-n1...")
        ops_code = self._extract_repo("ops-code-n1", "develop")
        result["repos"]["ops-code-n1"] = ops_code

        print("\n[2/3] Analisi ops-config-vde...")
        ops_config = self._extract_repo("ops-config-vde", "develop")
        result["repos"]["ops-config-vde"] = ops_config

        print("\n[3/3] Lettura file JCasC e configurazione Jenkins...")
        jcasc = self._extract_jcasc("ops-config-vde", "develop")
        result["jcasc"] = jcasc
        result["github_environments"] = self._build_github_environments(jcasc)

        print("\nAnalisi pattern e struttura...")
        all_groovy = ops_code.get("groovy_files", []) + ops_config.get("groovy_files", [])
        stage_sequence_counts = self._count_stage_sequences(all_groovy)
        groovy_call_counts = self._count_groovy_calls(all_groovy)

        global_vars = jcasc.get("global_variables", {})
        inventory = self._build_pipeline_inventory(
            ops_code, ops_config, stage_sequence_counts, groovy_call_counts, global_vars
        )
        inventory = self._populate_called_by(inventory)
        result["pipeline_inventory"] = inventory
        result["shared_library"] = self._extract_shared_library(ops_code)
        result["pattern_analysis"] = self._analyze_patterns(result["pipeline_inventory"])
        result["environment_config"] = self._extract_environment_config(ops_config)

        # salva discovery completo
        output_path = os.path.join(self.data_dir, "discovery_result.json")
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2, default=str)

        # salva mapping GitHub Actions
        self._write_github_mapping(result, self.data_dir)
        self._save_cache_index()

        types = Counter(p["github_mapping"]["type"] for p in result["pipeline_inventory"])
        print(f"\n{'='*50}")
        print(f"Discovery completato!")
        print(f"  Pipeline trovate:        {len(result['pipeline_inventory'])}")
        print(f"    - composite_action:    {types.get('composite_action', 0)}")
        print(f"    - reusable_workflow:   {types.get('reusable_workflow', 0)}")
        print(f"    - workflow:            {types.get('workflow', 0)}")
        print(f"  Shared lib functions:    {len(result['shared_library'])}")
        print(f"  GitHub Environments:     {len(result['github_environments'])}")
        print(f"  Credenziali estratte:    {len(jcasc.get('credentials', []))}")
        print(f"  Output:                  {output_path}")
        print(f"{'='*50}")

        return result

    # ------------------------------------------------------------------
    # METODI PRIVATI — HTTP
    # ------------------------------------------------------------------

    def _get(self, url: str, max_retries: int = 5) -> dict:
        time.sleep(self.SLEEP_BETWEEN_CALLS)
        for attempt in range(max_retries):
            try:
                resp = requests.get(url, auth=self.auth, timeout=30, verify=False)
                if resp.status_code == 429:
                    wait = 5 * (2 ** attempt)
                    print(f"  [RATE LIMIT] aspetto {wait}s...")
                    time.sleep(wait)
                    continue
                resp.raise_for_status()
                return resp.json()
            except requests.exceptions.RequestException as e:
                if attempt < max_retries - 1:
                    print(f"  [RETRY] Errore di rete ({e.__class__.__name__}), ritento in {5 * (2 ** attempt)}s...")
                    time.sleep(5 * (2 ** attempt))
                else:
                    raise e
        return {}

    def _get_text(self, url: str, max_retries: int = 5) -> str:
        time.sleep(self.SLEEP_BETWEEN_CALLS)
        for attempt in range(max_retries):
            try:
                resp = requests.get(url, auth=self.auth, timeout=30, verify=False)
                if resp.status_code == 429:
                    wait = 5 * (2 ** attempt)
                    print(f"  [RATE LIMIT] aspetto {wait}s...")
                    time.sleep(wait)
                    continue
                if resp.status_code == 200:
                    return resp.text
                return ""
            except Exception:
                if attempt < max_retries - 1:
                    time.sleep(5 * (2 ** attempt))
                else:
                    return ""
        return ""

    # ------------------------------------------------------------------
    # METODI PRIVATI — NAVIGAZIONE REPO
    # ------------------------------------------------------------------

    def _list_dir(self, repo: str, branch: str, path: str = "") -> list:
        url = f"{self.BASE_URL}/repositories/{self.workspace}/{repo}/src/{branch}/{path}"
        items = []
        while url:
            try:
                data = self._get(url)
                for item in data.get("values", []):
                    if item["type"] == "commit_file":
                        items.append(item)
                    elif item["type"] == "commit_directory":
                        sub_items = self._list_dir(repo, branch, item["path"])
                        items.extend(sub_items)
                url = data.get("next")
            except Exception as e:
                print(f"  [WARN] Errore listing {path}: {e}")
                break
        return items

    def _read_file_local(self, repo: str, path: str) -> str:
        local_path = os.path.join(self.data_dir, repo, path)
        if os.path.exists(local_path):
            with open(local_path, "r", encoding="utf-8") as f:
                return f.read()
        return ""

    def _read_file_remote(self, repo: str, commit_hash: str, path: str) -> str:
        url = f"{self.BASE_URL}/repositories/{self.workspace}/{repo}/src/{commit_hash}/{path}"
        content = self._get_text(url)
        if content:
            local_path = os.path.join(self.data_dir, repo, path)
            os.makedirs(os.path.dirname(local_path), exist_ok=True)
            with open(local_path, "w", encoding="utf-8") as f:
                f.write(content)
        return content

    def _read_file(self, repo: str, commit_hash: str, path: str) -> str:
        cache_key = f"{repo}/{path}"
        if cache_key in self.cache_index and self.cache_index[cache_key] == commit_hash:
            content = self._read_file_local(repo, path)
            if content:
                return content
        
        content = self._read_file_remote(repo, commit_hash, path)
        if content:
            self.cache_index[cache_key] = commit_hash
        return content

    def _read_file_by_path(self, repo: str, branch: str, path: str) -> str:
        """Legge un file da Bitbucket direttamente per path — senza commit hash."""
        content = self._read_file_local(repo, path)
        if content:
            return content
        url = f"{self.BASE_URL}/repositories/{self.workspace}/{repo}/src/{branch}/{path}"
        content = self._get_text(url)
        if content:
            local_path = os.path.join(self.data_dir, repo, path)
            os.makedirs(os.path.dirname(local_path), exist_ok=True)
            with open(local_path, "w", encoding="utf-8") as f:
                f.write(content)
        return content

    # ------------------------------------------------------------------
    # METODI PRIVATI — ESTRAZIONE REPO GROOVY
    # ------------------------------------------------------------------

    def _extract_repo(self, repo_name: str, branch: str) -> dict:
        result = {
            "repo": repo_name,
            "branch": branch,
            "files": [],
            "groovy_files": [],
            "config_files": [],
        }

        print(f"  Listing file in {repo_name}...")
        all_files = self._list_dir(repo_name, branch)
        result["files"] = [f["path"] for f in all_files]
        print(f"  → {len(all_files)} file trovati")

        groovy_files = [
            f for f in all_files
            if any(f["path"].endswith(ext) for ext in self.GROOVY_EXTENSIONS)
            or f["path"].endswith("Jenkinsfile")
        ]
        print(f"  → {len(groovy_files)} file Groovy da leggere")

        for i, f in enumerate(groovy_files):
            local_exists = os.path.exists(os.path.join(self.data_dir, repo_name, f["path"]))
            source = "locale" if local_exists else "API"
            print(f"    [{i+1}/{len(groovy_files)}] {f['path']} ({source})")
            commit_hash = f["commit"]["hash"]
            content = self._read_file(repo_name, commit_hash, f["path"])
            result["groovy_files"].append({
                "path": f["path"],
                "size": f.get("size", 0),
                "commit": commit_hash,
                "content": content,
                "parsed": self._parse_groovy(content, f["path"]),
            })

        config_files = [
            f for f in all_files
            if any(f["path"].endswith(ext) for ext in self.CONFIG_EXTENSIONS)
        ]
        result["config_files"] = [f["path"] for f in config_files]
        return result

    # ------------------------------------------------------------------
    # METODI PRIVATI — JCASC
    # ------------------------------------------------------------------

    def _extract_jcasc(self, repo: str, branch: str) -> dict:
        """
        Legge tutti i file JCasC da ops-config-vde e li parsa.
        Estrae variabili globali, credenziali, shared library config, runner K8s,
        e folder properties per ambiente.
        """
        jcasc = {
            "global_variables": {},
            "credentials": [],
            "shared_library": {},
            "runners": [],
            "folder_properties": {},
            "raw_files": {}
        }

        for file_path in self.JCASC_FILES:
            print(f"  Lettura {file_path}...")
            content = self._read_file_by_path(repo, branch, file_path)
            if not content:
                print(f"  [WARN] File non accessibile: {file_path}")
                continue

            jcasc["raw_files"][file_path] = content

            try:
                parsed = yaml.safe_load(content)
            except Exception as e:
                print(f"  [WARN] Errore parsing YAML {file_path}: {e}")
                continue

            if file_path.endswith("environment.yaml"):
                jcasc["global_variables"] = self._parse_environment_yaml(parsed)

            elif file_path.endswith("credentials.yaml"):
                jcasc["credentials"] = self._parse_credentials_yaml(parsed)

            elif file_path.endswith("sharedlib.yaml"):
                jcasc["shared_library"] = self._parse_sharedlib_yaml(parsed)

            elif file_path.endswith("casc.yaml"):
                jcasc["runners"] = self._parse_casc_yaml(parsed)

            elif file_path.endswith("jenkins-jobs.yaml"):
                jcasc["folder_properties"] = self._parse_folder_properties(parsed)

        print(f"  → {len(jcasc['global_variables'])} variabili globali")
        print(f"  → {len(jcasc['credentials'])} credenziali")
        print(f"  → {len(jcasc['runners'])} runner K8s")
        print(f"  → {len(jcasc['folder_properties'])} folder con proprietà specifiche")

        return jcasc

    def _parse_environment_yaml(self, parsed: dict) -> dict:
        """Estrae le variabili globali da environment.yaml."""
        variables = {}
        try:
            env_list = (
                parsed.get("jenkins", {})
                .get("globalNodeProperties", [{}])[0]
                .get("envVars", {})
                .get("env", [])
            )
            for item in env_list:
                key = item.get("key", "")
                value = item.get("value", "")
                if key:
                    variables[key] = value
        except Exception as e:
            print(f"  [WARN] Errore parsing environment.yaml: {e}")
        return variables

    def _parse_credentials_yaml(self, parsed: dict) -> list:
        """
        Estrae le credenziali da credentials.yaml.
        Classifica ogni credenziale per tipo e ambiente.
        """
        credentials = []
        try:
            cred_list = (
                parsed.get("credentials", {})
                .get("system", {})
                .get("domainCredentials", [{}])[0]
                .get("credentials", [])
            )
            for cred in cred_list:
                cred_type = list(cred.keys())[0] if cred else "unknown"
                cred_data = cred.get(cred_type, {})
                cred_id = cred_data.get("id", "")

                # determina l'ambiente dalla credenziale
                environment = "global"
                for env in ["int", "uat", "uat1", "prod", "dr"]:
                    if cred_id.startswith(env) or cred_id.endswith(env):
                        environment = env
                        break

                # determina il GitHub Secret name suggerito
                github_secret = self._suggest_github_secret_name(cred_id, cred_type)

                entry = {
                    "id": cred_id,
                    "type": cred_type,
                    "description": cred_data.get("description", ""),
                    "environment": environment,
                    "github_secret": github_secret,
                }

                # aggiungi valori sensibili — saranno i GitHub Secrets
                if cred_type == "azure":
                    entry["azure_client_id"] = cred_data.get("clientId", "")
                    entry["azure_subscription_id"] = cred_data.get("subscriptionId", "")
                    entry["azure_tenant_id"] = cred_data.get("tenant", "")
                    # NON includiamo clientSecret in chiaro nel JSON
                    entry["has_secret"] = True

                elif cred_type == "kubeconfig":
                    entry["cluster_description"] = cred_data.get("description", "")

                elif cred_type == "string":
                    # webhook URLs e token — valori non sensibili come webhook
                    value = cred_data.get("secret", "")
                    if "webhook" in cred_id.lower():
                        entry["webhook_url"] = value
                    elif "token" in cred_id.lower():
                        entry["has_secret"] = True

                elif cred_type == "usernamePassword":
                    entry["username"] = cred_data.get("username", "")
                    entry["has_secret"] = True

                elif cred_type == "basicSSHUserPrivateKey":
                    entry["username"] = cred_data.get("username", "")
                    entry["has_secret"] = True

                credentials.append(entry)
        except Exception as e:
            print(f"  [WARN] Errore parsing credentials.yaml: {e}")
        return credentials

    def _suggest_github_secret_name(self, cred_id: str, cred_type: str) -> str:
        """Suggerisce il nome del GitHub Secret corrispondente."""
        mapping = {
            "bitbucket_n1_ssh": "BITBUCKET_N1_SSH_KEY",
            "bitbucket_vde_ssh": "BITBUCKET_VDE_SSH_KEY",
            "bitbucket_vde_smoke_test_ssh": "BITBUCKET_VDE_SMOKE_TEST_SSH_KEY",
            "elcm-repo": "ELCM_REPO_SSH_KEY",
            "int": "AZURE_CREDENTIALS_INT",
            "uat": "AZURE_CREDENTIALS_UAT",
            "uat1": "AZURE_CREDENTIALS_UAT1",
            "prod": "AZURE_CREDENTIALS_PROD",
            "dr": "AZURE_CREDENTIALS_DR",
            "int_kc": "KUBECONFIG_INT",
            "uat_kc": "KUBECONFIG_UAT",
            "uat1_kc": "KUBECONFIG_UAT1",
            "prod_kc": "KUBECONFIG_PROD",
            "dr_kc": "KUBECONFIG_DR",
            "sonarqube_token": "SONARQUBE_TOKEN",
            "sonarqube_secret_webhook": "SONARQUBE_WEBHOOK_SECRET",
            "int_wcs_up": "WCS_SPIUSER_PASSWORD_INT",
            "uat_wcs_up": "WCS_SPIUSER_PASSWORD_UAT",
            "uat1_wcs_up": "WCS_SPIUSER_PASSWORD_UAT1",
            "prod_wcs_up": "WCS_SPIUSER_PASSWORD_PROD",
            "dr_wcs_up": "WCS_SPIUSER_PASSWORD_DR",
            "master-acr-ro-app": "ACR_MASTER_RO_CREDENTIALS",
            "hcl_appscan_cloud": "HCL_APPSCAN_CLOUD_CREDENTIALS",
            "analytics_teams_webhook": "ANALYTICS_TEAMS_WEBHOOK",
            "qa_teams_webhook": "QA_TEAMS_WEBHOOK",
            "nfr_teams_webhook": "NFR_TEAMS_WEBHOOK",
            "bff_teams_webhook": "BFF_TEAMS_WEBHOOK",
            "be_teams_webhook": "BE_TEAMS_WEBHOOK",
            "lambdatest_tunnel_credentials": "LAMBDATEST_TUNNEL_CREDENTIALS",
        }
        return mapping.get(cred_id, cred_id.upper().replace("-", "_").replace(".", "_"))

    def _parse_sharedlib_yaml(self, parsed: dict) -> dict:
        """Estrae la configurazione della shared library."""
        try:
            libs = (
                parsed.get("unclassified", {})
                .get("globalLibraries", {})
                .get("libraries", [])
            )
            if libs:
                lib = libs[0]
                scm = (
                    lib.get("retriever", {})
                    .get("modernSCM", {})
                    .get("scm", {})
                    .get("git", {})
                )
                return {
                    "name": lib.get("name", ""),
                    "default_version": lib.get("defaultVersion", ""),
                    "implicit": lib.get("implicit", False),
                    "repo": scm.get("remote", ""),
                    "credentials_id": scm.get("credentialsId", ""),
                    "library_path": lib.get("retriever", {})
                        .get("modernSCM", {})
                        .get("libraryPath", ""),
                    "github_mapping": {
                        "note": "Shared library functions diventano Composite Actions in platform-actions/"
                    }
                }
        except Exception as e:
            print(f"  [WARN] Errore parsing sharedlib.yaml: {e}")
        return {}

    def _parse_casc_yaml(self, parsed: dict) -> list:
        """Estrae la configurazione dei runner Kubernetes."""
        runners = []
        try:
            clouds = (
                parsed.get("jenkins", {})
                .get("clouds", [])
            )
            for cloud in clouds:
                k8s = cloud.get("kubernetes", {})
                if k8s:
                    runners.append({
                        "name": k8s.get("name", ""),
                        "namespace": k8s.get("namespace", ""),
                        "credentials_id": k8s.get("credentialsId", ""),
                        "jenkins_url": k8s.get("jenkinsUrl", ""),
                        "server_url": k8s.get("serverUrl", ""),
                        "github_mapping": {
                            "type": "self_hosted_runner",
                            "runs_on": f"self-hosted-{k8s.get('name', 'kubernetes')}",
                            "note": "Runner K8s su AKS — richiede self-hosted runner registrato sul cluster"
                        }
                    })
        except Exception as e:
            print(f"  [WARN] Errore parsing casc.yaml: {e}")
        return runners

    def _parse_folder_properties(self, parsed: dict) -> dict:
        """
        Estrae le folder properties per ambiente da jenkins-jobs.yaml.
        Queste sovrascrivono le variabili globali per folder specifiche.
        """
        folder_props = {}
        try:
            folders = parsed.get("folders", [])
            if folders:
                for folder in folders:
                    name = folder.get("name", "")
                    props = folder.get("properties", [])
                    if name and props:
                        folder_props[name] = {
                            p.get("name"): p.get("value")
                            for p in props
                            if p.get("name")
                        }
        except Exception as e:
            print(f"  [WARN] Errore parsing folder properties: {e}")
        return folder_props

    # ------------------------------------------------------------------
    # METODI PRIVATI — GITHUB ENVIRONMENTS
    # ------------------------------------------------------------------

    def _build_github_environments(self, jcasc: dict) -> dict:
        """
        Costruisce la mappa completa degli GitHub Environments.
        Per ogni ambiente (int, uat, uat1, prod, dr) definisce:
        - variables: variabili non sensibili da environment.yaml
        - secrets: credenziali sensibili da credentials.yaml
        - overrides: folder properties specifiche per ambiente
        - protection_rules: regole di approvazione
        - runner: tipo di runner K8s
        """
        global_vars = jcasc.get("global_variables", {})
        credentials = jcasc.get("credentials", [])
        folder_props = jcasc.get("folder_properties", {})
        runners = jcasc.get("runners", [])

        environments = {}
        env_names = ["int", "uat", "uat1", "prod", "dr"]

        # mappa runner per ambiente
        runner_map = {
            "int": "kubernetes",
            "uat": "kubernetes",
            "uat1": "kubernetes",
            "prod": "kubernetes-prod",
            "dr": "kubernetes-prod"
        }

        for env in env_names:
            # variabili globali — tutte le variabili da environment.yaml
            variables = dict(global_vars)

            # override con folder properties specifiche per ambiente
            folder_key = f"vde/{env}"
            if folder_key in folder_props:
                variables.update(folder_props[folder_key])

            # credenziali specifiche per questo ambiente
            env_secrets = []
            global_secrets = []
            for cred in credentials:
                if cred["environment"] == env:
                    env_secrets.append({
                        "jenkins_id": cred["id"],
                        "github_secret": cred["github_secret"],
                        "type": cred["type"],
                        "description": cred.get("description", ""),
                    })
                elif cred["environment"] == "global":
                    global_secrets.append({
                        "jenkins_id": cred["id"],
                        "github_secret": cred["github_secret"],
                        "type": cred["type"],
                        "description": cred.get("description", ""),
                    })

            if env == "uat1" and not env_secrets:
                for cred in credentials:
                    if cred["environment"] == "uat":
                        env_secrets.append({
                            "jenkins_id": cred["id"],
                            "github_secret": cred["github_secret"],
                            "type": cred["type"],
                            "description": cred.get("description", ""),
                        })

            # separa variabili sensibili da non sensibili
            sensitive_keys = {
                k for k in variables
                if any(s in k.upper() for s in ["SECRET", "PASSWORD", "TOKEN", "KEY", "PWD", "PASSPHRASE"])
            }

            environments[env] = {
                "name": env,
                "protection_rules": "required_reviewers" if env in ["prod", "dr"] else "none",
                "runner": runner_map.get(env, "self-hosted"),
                "variables": {
                    k: v for k, v in variables.items()
                    if k not in sensitive_keys
                },
                "secrets_from_env_specific": env_secrets,
                "secrets_from_global": global_secrets,
                "folder_overrides": folder_props.get(f"vde/{env}", {}),
                "github_mapping": {
                    "environment_name": env,
                    "protection_rules": "required_reviewers" if env in ["prod", "dr"] else "none",
                    "runs_on": runner_map.get(env, "self-hosted"),
                }
            }

        return environments

    # ------------------------------------------------------------------
    # METODI PRIVATI — PARSING GROOVY
    # ------------------------------------------------------------------

    def _parse_groovy(self, content: str, path: str) -> dict:
        if not content:
            return {}
        return {
            "path": path,
            "pipeline_type": self._detect_pipeline_type(content),
            "stages": self._extract_stages(content),
            "shared_lib_calls": self._extract_shared_lib_calls(content),
            "credentials_used": self._extract_credentials(content),
            "env_variables": self._extract_env_variables(content),
            "makefile_targets": self._extract_makefile_targets(content),
            "has_qa_approval": "input" in content and "message" in content,
            "has_folder_properties": "withFolderProperties" in content,
            "has_cron_trigger": "cron" in content.lower(),
            "uses_kubernetes": "kubernetes" in content.lower() or "kubectl" in content,
            "uses_docker": "docker" in content.lower(),
            "uses_azure": "azure" in content.lower() or "azureServicePrincipal" in content,
            "notification_type": self._detect_notification(content),
        }

    def _detect_pipeline_type(self, content: str) -> str:
        if "pipeline {" in content:
            return "declarative"
        elif "node {" in content or "node(" in content:
            return "scripted"
        elif "def call(" in content:
            return "shared_lib_function"
        return "unknown"

    def _extract_stages(self, content: str) -> list:
        stages = re.findall(r"stage\s*\(\s*['\"]([^'\"]+)['\"]", content)
        return list(dict.fromkeys(stages))

    def _extract_shared_lib_calls(self, content: str) -> list:
        known_funcs = [
            "init", "n1_checkout", "ops_checkout", "ops_cms_checkout",
            "ops_cms_light_checkout", "dataload_sh", "setbuildname",
            "emailext", "Utils", "touch", "withFolderProperties", "setBuildName"
        ]
        return [f for f in known_funcs if re.search(rf"\b{f}\s*[\(\{{]", content)]

    def _extract_credentials(self, content: str) -> list:
        creds = re.findall(r"credentialsId\s*:\s*['\"]?([^'\")\s,]+)['\"]?", content)
        creds += re.findall(r"azureServicePrincipal\s*\(\s*['\"]?([^'\")\s]+)['\"]?\s*\)", content)
        creds += re.findall(r"kubeconfigFile\s*\([^)]*credentialsId\s*:\s*['\"]?([^'\")\s,]+)", content)
        return list(set([c.strip() for c in creds if c.strip()]))

    def _extract_env_variables(self, content: str) -> list:
        env_vars = re.findall(r"env\.(\w+)", content)
        env_vars += re.findall(r"\$\{(\w+)\}", content)
        return list(set([v for v in env_vars if v and not v.startswith("BUILD")]))

    def _extract_makefile_targets(self, content: str) -> list:
        targets = re.findall(r"make\s+([\w\-_]+(?:-\$\{\w+\})?(?:-\w+)*)", content)
        return list(set(targets))

    def _detect_notification(self, content: str) -> str:
        if "office365ConnectorWebhooks" in content or "Teams" in content.lower():
            return "teams"
        elif "emailext" in content or "mail" in content.lower():
            return "email"
        elif "slack" in content.lower():
            return "slack"
        return "none"

    # ------------------------------------------------------------------
    # METODI PRIVATI — CLASSIFICAZIONE GITHUB ACTIONS
    # ------------------------------------------------------------------

    def _count_stage_sequences(self, all_groovy: list) -> Counter:
        sequences = []
        for f in all_groovy:
            stages = tuple(f.get("parsed", {}).get("stages", []))
            if stages:
                sequences.append(stages)
        return Counter(sequences)

    def _count_groovy_calls(self, all_groovy: list) -> Counter:
        """
        Conta quante volte ogni Groovy viene chiamato INLINE come funzione
        da altri Groovy — ovvero con la sintassi nome() o nome(args).
        Questo identifica le vere Composite Actions: funzioni riutilizzabili
        chiamate come step inline, non pipeline triggerate con build job:.
        Esempi validi: init(), dataload_sh(script), setBuildName()
        Esempi esclusi: build job: acpload, stage(acpload), // acpload
        """
        call_counts = Counter()
        for f in all_groovy:
            content = f.get("content", "")
            for other_f in all_groovy:
                if other_f["path"] == f["path"]:
                    continue
                other_name = os.path.basename(other_f["path"]).replace(".groovy", "")
                # cerca solo chiamate come funzione: nome( oppure nome {
                # NON semplice presenza del nome nel testo
                if re.search(rf"\b{re.escape(other_name)}\s*[\({{]", content):
                    call_counts[other_f["path"]] += 1
        return call_counts

    def _classify_github_type(self, content, path, stage_sequence_counts, groovy_call_counts) -> str:
        if "sharedlib/vars" in path:
            return "composite_action"
        if "def call(" in content:
            return "composite_action"
        if groovy_call_counts.get(path, 0) >= 3:
            return "composite_action"
        stages = tuple(self._extract_stages(content))
        if stages and len(stages) >= 2 and stage_sequence_counts.get(stages, 0) >= 3:
            return "reusable_workflow"
        return "workflow"

    def _classification_reason(self, content, path, stage_sequence_counts, groovy_call_counts) -> str:
        if "sharedlib/vars" in path:
            return "sta in sharedlib/vars/"
        if "def call(" in content:
            return "ha def call() — e' una funzione richiamabile"
        call_count = groovy_call_counts.get(path, 0)
        if call_count >= 3:
            return f"viene chiamato da {call_count} altri Groovy"
        stages = tuple(self._extract_stages(content))
        seq_count = stage_sequence_counts.get(stages, 0)
        if stages and seq_count >= 3:
            return f"stessa sequenza di stage in {seq_count} pipeline"
        return "pipeline specifica — non riutilizzata"

    # ------------------------------------------------------------------
    # METODI PRIVATI — ANALISI
    # ------------------------------------------------------------------

    def _detect_app_repo(self, env_variables: list, global_vars: dict) -> str:
        """Determina la repo applicativa di una pipeline dalle variabili che usa."""
        repo_var_map = {
            "SSR_REPO": "n1-fe",
            "FE_REPO": "fe-vde",
            "HC_REPO": "hc-bp",
            "HC_PROJECT_REPO": "hc-config-vde",
            "BFF_REPO": "bff-vde",
            "BFFJAVA_REPO": "n1-bff-java",
            "MDT_REPO": "mdt-core",
            "CST_REPO": "cst-distributables",
            "NRT_REPO": "n1-nrt",
            "SMOKE_TEST_REPO": "fe-vde-ui-test-automation",
            "CSV_GEN_REPO": "n1-reports-csv-generator",
            "T8_REPO": "cm-transl8r",
            "ABRK_REPO": "algolia-business-ranking",
        }
        for var in env_variables:
            if var in repo_var_map:
                return repo_var_map[var]
        return "operations"

    def _extract_notification_targets(self, content: str) -> list:
        """Estrae destinatari notifiche (email e webhook Teams) dal contenuto Groovy."""
        targets = []
        # email addresses
        emails = re.findall(r"[\w.-]+@[\w.-]+\.\w+", content)
        targets.extend([e for e in emails if e not in targets])
        # teams webhook variable references
        webhooks = re.findall(r"\b(\w+_WEBHOOK)\b", content)
        targets.extend([w for w in set(webhooks) if w not in targets])
        return targets

    def _populate_called_by(self, inventory: list) -> list:
        """
        Popola le relazioni tra le pipeline:
        - composite_action: array 'called_by' con i path dei Groovy che la chiamano.
        - reusable_workflow: array 'similar_pipelines' con i path di chi ha gli stessi stage.
        """
        for item in inventory:
            item_type = item["github_mapping"]["type"]
            
            if item_type == "composite_action":
                name = os.path.basename(item["groovy_path"]).replace(".groovy", "")
                callers = []
                for other in inventory:
                    if other["groovy_path"] == item["groovy_path"]:
                        continue
                    # cerca nelle stages o env_variables o shared_lib_calls
                    if name in other.get("shared_lib_calls", []):
                        callers.append(other["groovy_path"])
                item["github_mapping"]["called_by"] = callers
                
            elif item_type == "reusable_workflow":
                item_stages = item.get("stages", [])
                similar = []
                for other in inventory:
                    if other["groovy_path"] == item["groovy_path"]:
                        continue
                    if other.get("stages", []) == item_stages:
                        similar.append(other["groovy_path"])
                item["github_mapping"]["similar_pipelines"] = similar

        return inventory

    def _build_pipeline_inventory(self, ops_code, ops_config, stage_sequence_counts, groovy_call_counts, global_vars=None) -> list:
        inventory = []
        global_vars = global_vars or {}
        all_groovy = ops_code.get("groovy_files", []) + ops_config.get("groovy_files", [])

        for f in all_groovy:
            parsed = f.get("parsed", {})
            path = f["path"]
            content = f.get("content", "")

            github_type = self._classify_github_type(content, path, stage_sequence_counts, groovy_call_counts)

            if "sharedlib/vars" in path or "sharedlib" in path:
                domain = "shared-library"
            elif "HCLCommerce" in path:
                domain = "hclcommerce"
            elif "APIM" in path:
                domain = "apim"
            elif "Coremedia" in path:
                domain = "coremedia"
            elif "DR" in path:
                domain = "dr"
            elif "Infrastructure" in path:
                domain = "infrastructure"
            elif "Monitoring" in path:
                domain = "monitoring"
            elif "Jenkins/seedjobs" in path:
                domain = "jenkins-utils"
            elif "Azure" in path:
                domain = "azure"
            else:
                domain = "operations"

            name = os.path.basename(path).replace(".groovy", "")
            if github_type == "composite_action":
                converted_path = f".github/actions/{name}/action.yml"
            else:
                converted_path = f".github/workflows/{name}.yml"

            # classifica credenziali in static vs dynamic
            raw_creds = parsed.get("credentials_used", [])
            static_secrets = [c for c in raw_creds if "${" not in c and "+" not in c]
            dynamic_secrets = [c for c in raw_creds if "${" in c or "+" in c]

            # determina repo applicativa
            if "sharedlib/vars" in path:
                app_repo = "platform"
            else:
                app_repo = self._detect_app_repo(parsed.get("env_variables", []), global_vars)

            # notifica con destinatari
            notif_targets = self._extract_notification_targets(content)

            inventory.append({
                "groovy_path": path,
                "domain": domain,
                "app_repo": app_repo,
                "stages": [s.lower().replace(" ", "_") for s in parsed.get("stages", [])],
                "shared_lib_calls": parsed.get("shared_lib_calls", []),
                "secrets_required": static_secrets,
                "dynamic_env_vars": dynamic_secrets,
                "env_variables": parsed.get("env_variables", []),
                "makefile_targets": parsed.get("makefile_targets", []),
                "has_qa_approval": parsed.get("has_qa_approval", False),
                "has_folder_properties": parsed.get("has_folder_properties", False),
                "uses_kubernetes": parsed.get("uses_kubernetes", False),
                "uses_docker": parsed.get("uses_docker", False),
                "uses_azure": parsed.get("uses_azure", False),
                "notification_type": parsed.get("notification_type", "none"),
                "notification_targets": notif_targets,
                "github_mapping": {
                    "type": github_type,
                    "suggested_name": name,
                    "converted_path": converted_path,
                    "classification_reason": self._classification_reason(
                        content, path, stage_sequence_counts, groovy_call_counts
                    ),
                    "called_by": [],
                }
            })

        return inventory

    def _extract_shared_library(self, ops_code: dict) -> dict:
        shared_lib = {}
        for f in ops_code.get("groovy_files", []):
            if "sharedlib/vars" not in f["path"]:
                continue
            func_name = os.path.basename(f["path"]).replace(".groovy", "")
            parsed = f.get("parsed", {})
            shared_lib[func_name] = {
                "path": f["path"],
                "size": f.get("size", 0),
                "credentials_used": parsed.get("credentials_used", []),
                "env_variables": parsed.get("env_variables", []),
                "github_mapping": {
                    "type": "composite_action",
                    "suggested_path": f".github/actions/{func_name}/action.yml",
                }
            }
        return shared_lib

    def _analyze_patterns(self, inventory: list) -> dict:
        all_stages = []
        for item in inventory:
            all_stages.extend(item.get("stages", []))
        stage_counts = Counter(all_stages)

        reusable_candidates = {
            stage: count
            for stage, count in stage_counts.items()
            if count >= 3
        }

        all_creds = []
        for item in inventory:
            all_creds.extend(item.get("credentials_used", []))

        all_calls = []
        for item in inventory:
            all_calls.extend(item.get("shared_lib_calls", []))

        return {
            "reusable_workflow_candidates": reusable_candidates,
            "most_used_credentials": dict(Counter(all_creds).most_common(10)),
            "most_used_shared_lib_functions": dict(Counter(all_calls).most_common(10)),
            "pipelines_with_qa_approval": sum(1 for i in inventory if i.get("has_qa_approval")),
            "pipelines_with_kubernetes": sum(1 for i in inventory if i.get("uses_kubernetes")),
            "pipelines_with_azure": sum(1 for i in inventory if i.get("uses_azure")),
        }

    def _extract_environment_config(self, ops_config: dict) -> dict:
        config = {}
        environments = ["int", "uat", "uat1", "prod", "dr"]
        for env in environments:
            env_files = [f for f in ops_config.get("files", []) if env in f.lower()]
            config[env] = {
                "files": env_files,
                "helm_files": [f for f in env_files if "helm" in f.lower()],
                "docker_files": [f for f in env_files if "docker" in f.lower()],
                "azure_files": [f for f in env_files if "azure" in f.lower()],
                "github_mapping": {
                    "environment_name": env,
                    "protection_rules": "required_reviewers" if env in ["prod", "dr"] else "none",
                }
            }
        return config

    # ------------------------------------------------------------------
    # METODI PRIVATI — OUTPUT
    # ------------------------------------------------------------------

    def _write_github_mapping(self, result: dict, output_dir: str):
        inventory = result.get("pipeline_inventory", [])
        shared_lib = result.get("shared_library", {})
        github_environments = result.get("github_environments", {})
        jcasc = result.get("jcasc", {})

        mapping = {
            "composite_actions": [],
            "reusable_workflows": [],
            "workflows": [],
            "shared_library": [],
            "environments": {},
            "runners": jcasc.get("runners", []),
            "shared_lib_config": jcasc.get("shared_library", {}),
        }

        for item in inventory:
            gm = item.get("github_mapping", {})
            entry = {
                "source": item["groovy_path"],
                "target": gm.get("converted_path", ""),
                "reason": gm.get("classification_reason", ""),
                "domain": item.get("domain", ""),
                "app_repo": item.get("app_repo", "unknown"),
                "stages": item.get("stages", []),
                "shared_lib_calls": item.get("shared_lib_calls", []),
                "credentials_used": item.get("credentials_used", []),
                "has_qa_approval": item.get("has_qa_approval", False),
                "uses_kubernetes": item.get("uses_kubernetes", False),
                "uses_azure": item.get("uses_azure", False),
                "notification_type": item.get("notification_type", "none"),
            }
            if "called_by" in gm:
                entry["called_by"] = gm["called_by"]
            if "similar_pipelines" in gm:
                entry["similar_pipelines"] = gm["similar_pipelines"]
            t = gm.get("type", "workflow")
            if t == "composite_action":
                mapping["composite_actions"].append(entry)
            elif t == "reusable_workflow":
                mapping["reusable_workflows"].append(entry)
            else:
                mapping["workflows"].append(entry)

        for func_name, data in shared_lib.items():
            mapping["shared_library"].append({
                "function": func_name,
                "source": data["path"],
                "target": data["github_mapping"]["suggested_path"],
                "credentials_used": data.get("credentials_used", []),
                "env_variables": data.get("env_variables", []),
            })

        for env, data in github_environments.items():
            mapping["environments"][env] = {
                "protection_rules": data["github_mapping"]["protection_rules"],
                "runner": data["github_mapping"]["runs_on"],
                "variables": data.get("variables", {}),
                "secrets": data.get("secrets_from_env_specific", []),
                "global_secrets": data.get("secrets_from_global", []),
                "folder_overrides": data.get("folder_overrides", {}),
            }

        mapping["summary"] = {
            "total_pipelines": len(inventory),
            "composite_actions": len(mapping["composite_actions"]),
            "reusable_workflows": len(mapping["reusable_workflows"]),
            "workflows": len(mapping["workflows"]),
            "shared_library_functions": len(mapping["shared_library"]),
            "environments": len(mapping["environments"]),
            "total_credentials": len(jcasc.get("credentials", [])),
            "total_global_variables": len(jcasc.get("global_variables", {})),
        }

        output_path = os.path.join(output_dir, "github_mapping.json")
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(mapping, f, indent=2, default=str)

        print(f"  [OK] github_mapping.json → {output_path}")

        # CSV Export
        csv_path = os.path.join(output_dir, "github_mapping.csv")
        try:
            with open(csv_path, "w", encoding="utf-8", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["source", "app_repo", "type", "target", "domain", "has_qa_approval", "uses_kubernetes", "uses_azure", "notification_type"])
                
                type_map = {
                    "composite_actions": "composite_action",
                    "reusable_workflows": "reusable_workflow",
                    "workflows": "workflow"
                }
                
                for category, type_name in type_map.items():
                    for item in mapping.get(category, []):
                        writer.writerow([
                            item.get("source", ""),
                            item.get("app_repo", ""),
                            type_name,
                            item.get("target", ""),
                            item.get("domain", ""),
                            item.get("has_qa_approval", False),
                            item.get("uses_kubernetes", False),
                            item.get("uses_azure", False),
                            item.get("notification_type", "")
                        ])
            print(f"  [OK] github_mapping.csv → {csv_path}")
        except Exception as e:
            print(f"  [WARN] Impossibile scrivere il CSV: {e}")

        return mapping

    