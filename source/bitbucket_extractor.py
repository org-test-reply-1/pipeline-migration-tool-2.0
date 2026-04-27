import os
import json
import re
import urllib3
import requests
from requests.auth import HTTPBasicAuth
from dotenv import load_dotenv

load_dotenv()
urllib3.disable_warnings()


class BitbucketExtractor:
    """
    Estrae da Bitbucket tutte le informazioni necessarie per la migrazione.

    Analizza due repository:
    - ops-code-n1   : contiene i Jenkinsfile/Groovy e la shared library
    - ops-config-vde: contiene le configurazioni degli ambienti

    Output: JSON strutturato in data/bitbucket/{workspace}/discovery_result.json

    Uso:
        extractor = BitbucketExtractor(workspace, user, token)
        extractor.extract_all()
    """

    BASE_URL = "https://api.bitbucket.org/2.0"

    # repo da analizzare
    REPOS = {
        "ops-code-n1": {
            "branch": "develop",
            "role": "pipelines",        # contiene Jenkinsfile e shared lib
            "groovy_dirs": ["HCLCommerce/jenkins", "Jenkins/sharedlib/vars"],
        },
        "ops-config-vde": {
            "branch": "develop",
            "role": "config",           # contiene configurazioni ambienti
            "config_dirs": ["helm", "azure", "docker", "jenkins"],
        }
    }

    # estensioni file da leggere
    GROOVY_EXTENSIONS = {".groovy", ".Jenkinsfile"}
    CONFIG_EXTENSIONS = {".yaml", ".yml", ".json", ".env", ".properties"}

    def __init__(self, workspace: str, user: str, token: str):
        self.workspace = workspace
        self.auth = HTTPBasicAuth(user, token)
        self.data_dir = os.path.join("data", "bitbucket", workspace)
        os.makedirs(self.data_dir, exist_ok=True)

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
            "pipeline_inventory": [],       # tutte le pipeline con metadati
            "shared_library": {},           # funzioni shared lib → Composite Actions
            "pattern_analysis": {},         # pattern ripetuti → Reusable Workflows
            "environment_config": {},       # config per ambiente → GitHub Environments
        }

        # analizza ops-code-n1
        print("\n[1/2] Analisi ops-code-n1...")
        ops_code = self._extract_repo("ops-code-n1", "develop")
        result["repos"]["ops-code-n1"] = ops_code

        # costruisce inventory pipeline dai Groovy
        print("\n[2/2] Analisi ops-config-vde...")
        ops_config = self._extract_repo("ops-config-vde", "develop")
        result["repos"]["ops-config-vde"] = ops_config

        # analisi pattern
        print("\nAnalisi pattern e struttura...")
        result["pipeline_inventory"] = self._build_pipeline_inventory(ops_code)
        result["shared_library"] = self._extract_shared_library(ops_code)
        result["pattern_analysis"] = self._analyze_patterns(result["pipeline_inventory"])
        result["environment_config"] = self._extract_environment_config(ops_config)

        # salva output
        output_path = os.path.join(self.data_dir, "discovery_result.json")
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2, default=str)

        # stampa riepilogo
        print(f"\n{'='*50}")
        print(f"Discovery completato!")
        print(f"  Pipeline trovate:        {len(result['pipeline_inventory'])}")
        print(f"  Shared lib functions:    {len(result['shared_library'])}")
        print(f"  Pattern identificati:    {len(result['pattern_analysis'])}")
        print(f"  Config ambienti:         {len(result['environment_config'])}")
        print(f"  Output:                  {output_path}")
        print(f"{'='*50}")

        return result

    # ------------------------------------------------------------------
    # METODI PRIVATI — NAVIGAZIONE REPO
    # ------------------------------------------------------------------

    def _get(self, url: str) -> dict:
        """GET con gestione errori e paginazione automatica"""
        resp = requests.get(url, auth=self.auth, timeout=30)
        resp.raise_for_status()
        return resp.json()

    def _get_text(self, url: str) -> str:
        """GET che restituisce testo raw — per leggere i file Groovy"""
        resp = requests.get(url, auth=self.auth, timeout=30)
        if resp.status_code == 200:
            return resp.text
        return ""

    def _list_dir(self, repo: str, branch: str, path: str = "") -> list:
        """
        Lista ricorsiva di tutti i file in una cartella.
        Gestisce la paginazione automaticamente.
        """
        url = f"{self.BASE_URL}/repositories/{self.workspace}/{repo}/src/{branch}/{path}"
        items = []

        while url:
            try:
                data = self._get(url)
                for item in data.get("values", []):
                    if item["type"] == "commit_file":
                        items.append(item)
                    elif item["type"] == "commit_directory":
                        # esplora ricorsivamente
                        sub_items = self._list_dir(repo, branch, item["path"])
                        items.extend(sub_items)
                url = data.get("next")
            except Exception as e:
                print(f"  [WARN] Errore listing {path}: {e}")
                break

        return items

    def _read_file(self, repo: str, commit_hash: str, path: str) -> str:
        """Legge il contenuto di un file da Bitbucket"""
        url = f"{self.BASE_URL}/repositories/{self.workspace}/{repo}/src/{commit_hash}/{path}"
        return self._get_text(url)

    # ------------------------------------------------------------------
    # METODI PRIVATI — ESTRAZIONE REPO
    # ------------------------------------------------------------------

    def _extract_repo(self, repo_name: str, branch: str) -> dict:
        """Estrae la struttura completa di una repo"""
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

        # filtra e legge i file Groovy
        groovy_files = [
            f for f in all_files
            if any(f["path"].endswith(ext) for ext in self.GROOVY_EXTENSIONS)
            or f["path"].endswith("Jenkinsfile")
        ]
        print(f"  → {len(groovy_files)} file Groovy da leggere")

        for i, f in enumerate(groovy_files):
            print(f"    [{i+1}/{len(groovy_files)}] {f['path']}")
            commit_hash = f["commit"]["hash"]
            content = self._read_file(repo_name, commit_hash, f["path"])
            result["groovy_files"].append({
                "path": f["path"],
                "size": f.get("size", 0),
                "commit": commit_hash,
                "content": content,
                "parsed": self._parse_groovy(content, f["path"]),
            })

            # salva il file localmente
            local_path = os.path.join(self.data_dir, repo_name, f["path"])
            os.makedirs(os.path.dirname(local_path), exist_ok=True)
            with open(local_path, "w", encoding="utf-8") as out:
                out.write(content)

        # filtra file di configurazione
        config_files = [
            f for f in all_files
            if any(f["path"].endswith(ext) for ext in self.CONFIG_EXTENSIONS)
        ]
        result["config_files"] = [f["path"] for f in config_files]

        return result

    # ------------------------------------------------------------------
    # METODI PRIVATI — PARSING GROOVY
    # ------------------------------------------------------------------

    def _parse_groovy(self, content: str, path: str) -> dict:
        """
        Estrae informazioni strutturate da un file Groovy.
        Identifica stage, credenziali, variabili, chiamate shared lib,
        chiamate Makefile — tutto quello che serve per il mapping su GitHub.
        """
        if not content:
            return {}

        parsed = {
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

        return parsed

    def _detect_pipeline_type(self, content: str) -> str:
        """Determina se la pipeline è declarative, scripted o shared lib function"""
        if "pipeline {" in content:
            return "declarative"
        elif "node {" in content or "node(" in content:
            return "scripted"
        elif "def call(" in content or "def call(" in content:
            return "shared_lib_function"
        return "unknown"

    def _extract_stages(self, content: str) -> list:
        """Estrae i nomi degli stage dalla pipeline"""
        stages = re.findall(r"stage\s*\(\s*['\"]([^'\"]+)['\"]", content)
        return list(dict.fromkeys(stages))  # deduplicati mantenendo ordine

    def _extract_shared_lib_calls(self, content: str) -> list:
        """Trova tutte le chiamate a funzioni della shared library"""
        known_funcs = [
            "init", "n1_checkout", "ops_checkout", "ops_cms_checkout",
            "ops_cms_light_checkout", "dataload_sh", "setbuildname",
            "emailext", "Utils", "touch", "withFolderProperties", "setBuildName"
        ]
        found = []
        for func in known_funcs:
            if re.search(rf"\b{func}\s*[\(\{{]", content):
                found.append(func)
        return found

    def _extract_credentials(self, content: str) -> list:
        """Estrae tutti i credentialsId usati"""
        creds = re.findall(r"credentialsId\s*:\s*['\"]?([^'\")\s,]+)['\"]?", content)
        creds += re.findall(r"credentialsId\s*=\s*['\"]([^'\"]+)['\"]", content)
        creds += re.findall(r"withCredentials\s*\(\s*\[([^\]]+)\]", content)
        # estrai id da azureServicePrincipal e kubeconfigFile
        creds += re.findall(r"azureServicePrincipal\s*\(\s*['\"]?([^'\")\s]+)['\"]?\s*\)", content)
        creds += re.findall(r"kubeconfigFile\s*\([^)]*credentialsId\s*:\s*['\"]?([^'\")\s,]+)", content)
        return list(set([c.strip() for c in creds if c.strip()]))

    def _extract_env_variables(self, content: str) -> list:
        """Estrae le variabili di ambiente usate"""
        env_vars = re.findall(r"env\.(\w+)", content)
        env_vars += re.findall(r"\$\{(\w+)\}", content)
        env_vars += re.findall(r"withFolderProperties\s*\{[^}]*?(\w+)\s*=\s*env\.\w+", content)
        return list(set([v for v in env_vars if v and not v.startswith("BUILD")]))

    def _extract_makefile_targets(self, content: str) -> list:
        """Estrae i target Makefile chiamati"""
        targets = re.findall(r"make\s+([\w\-_]+(?:-\$\{\w+\})?(?:-\w+)*)", content)
        return list(set(targets))

    def _detect_notification(self, content: str) -> str:
        """Rileva il tipo di notifica usata"""
        if "office365ConnectorWebhooks" in content or "Teams" in content.lower():
            return "teams"
        elif "emailext" in content or "mail" in content.lower():
            return "email"
        elif "slack" in content.lower():
            return "slack"
        return "none"

    # ------------------------------------------------------------------
    # METODI PRIVATI — ANALISI
    # ------------------------------------------------------------------

    def _build_pipeline_inventory(self, ops_code: dict) -> list:
        """
        Costruisce l'inventario completo delle pipeline.
        Mappa ogni Groovy al job Jenkins corrispondente.
        """
        inventory = []
        for f in ops_code.get("groovy_files", []):
            parsed = f.get("parsed", {})
            path = f["path"]

            # determina il tipo di pipeline dal path
            pipeline_type = "unknown"
            if "jenkins" in path.lower() and "sharedlib" not in path.lower():
                pipeline_type = "pipeline"
            elif "sharedlib/vars" in path:
                pipeline_type = "shared_lib_function"

            # determina il dominio applicativo dal path
            domain = "unknown"
            if "HCLCommerce" in path:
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

            inventory.append({
                "groovy_path": path,
                "pipeline_type": pipeline_type,
                "domain": domain,
                "stages": parsed.get("stages", []),
                "shared_lib_calls": parsed.get("shared_lib_calls", []),
                "credentials_used": parsed.get("credentials_used", []),
                "env_variables": parsed.get("env_variables", []),
                "makefile_targets": parsed.get("makefile_targets", []),
                "has_qa_approval": parsed.get("has_qa_approval", False),
                "has_folder_properties": parsed.get("has_folder_properties", False),
                "uses_kubernetes": parsed.get("uses_kubernetes", False),
                "uses_docker": parsed.get("uses_docker", False),
                "uses_azure": parsed.get("uses_azure", False),
                "notification_type": parsed.get("notification_type", "none"),
                # mapping GitHub Actions
                "github_mapping": {
                    "type": "reusable_workflow" if pipeline_type == "pipeline" else "composite_action",
                    "suggested_name": os.path.basename(path).replace(".groovy", "").replace(".Jenkinsfile", ""),
                    "converted_path": f".github/workflows/{os.path.basename(path).replace('.groovy', '.yml')}",
                }
            })

        return inventory

    def _extract_shared_library(self, ops_code: dict) -> dict:
        """
        Estrae le funzioni della shared library.
        Ogni funzione → Composite Action su GitHub.
        """
        shared_lib = {}
        for f in ops_code.get("groovy_files", []):
            if "sharedlib/vars" not in f["path"]:
                continue
            func_name = os.path.basename(f["path"]).replace(".groovy", "")
            parsed = f.get("parsed", {})
            shared_lib[func_name] = {
                "path": f["path"],
                "size": f.get("size", 0),
                "stages": parsed.get("stages", []),
                "credentials_used": parsed.get("credentials_used", []),
                "env_variables": parsed.get("env_variables", []),
                # mapping GitHub Actions
                "github_mapping": {
                    "type": "composite_action",
                    "suggested_path": f".github/actions/{func_name}/action.yml",
                }
            }
        return shared_lib

    def _analyze_patterns(self, inventory: list) -> dict:
        """
        Identifica pattern ripetuti tra le pipeline.
        Stage identici in più pipeline → candidati a Reusable Workflow.
        """
        from collections import Counter

        # conta quante pipeline usano ogni stage
        all_stages = []
        for item in inventory:
            all_stages.extend(item.get("stages", []))
        stage_counts = Counter(all_stages)

        # stage che appaiono in più di 3 pipeline → candidati Reusable Workflow
        reusable_candidates = {
            stage: count
            for stage, count in stage_counts.items()
            if count >= 3
        }

        # conta uso credenziali
        all_creds = []
        for item in inventory:
            all_creds.extend(item.get("credentials_used", []))
        cred_counts = Counter(all_creds)

        # conta uso shared lib functions
        all_calls = []
        for item in inventory:
            all_calls.extend(item.get("shared_lib_calls", []))
        call_counts = Counter(all_calls)

        return {
            "reusable_workflow_candidates": reusable_candidates,
            "most_used_credentials": dict(cred_counts.most_common(10)),
            "most_used_shared_lib_functions": dict(call_counts.most_common(10)),
            "pipelines_with_qa_approval": sum(1 for i in inventory if i.get("has_qa_approval")),
            "pipelines_with_kubernetes": sum(1 for i in inventory if i.get("uses_kubernetes")),
            "pipelines_with_azure": sum(1 for i in inventory if i.get("uses_azure")),
        }

    def _extract_environment_config(self, ops_config: dict) -> dict:
        """
        Estrae le configurazioni per ambiente da ops-config-vde.
        Identifica environments, variabili e secrets per ogni ambiente.
        """
        config = {}
        environments = ["int1", "int2", "int3", "uat", "dr"]

        for env in environments:
            env_files = [
                f for f in ops_config.get("files", [])
                if env in f.lower()
            ]
            config[env] = {
                "files": env_files,
                "helm_files": [f for f in env_files if "helm" in f.lower()],
                "docker_files": [f for f in env_files if "docker" in f.lower()],
                "azure_files": [f for f in env_files if "azure" in f.lower()],
                # mapping GitHub Actions
                "github_mapping": {
                    "environment_name": env,
                    "protection_rules": "required_reviewers" if env in ["uat", "dr"] else "none",
                }
            }

        return config
