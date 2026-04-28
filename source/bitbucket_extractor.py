import os
import json
import re
import time
import urllib3
import requests
from collections import Counter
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

    Strategia:
    - Se i file sono gia' in locale (da run precedente) li legge dal filesystem
    - Altrimenti li scarica da Bitbucket con rate limit proattivo (sleep 0.3s)

    Classificazione GitHub Actions:
    - Composite Action  : sta in sharedlib/vars/ OPPURE ha def call() OPPURE
                          viene chiamato come funzione in 3+ pipeline
    - Reusable Workflow : la stessa sequenza di stage appare in 3+ pipeline
    - Workflow normale  : tutto il resto

    Output: JSON strutturato in data/bitbucket/{workspace}/discovery_result.json
    """

    BASE_URL = "https://api.bitbucket.org/2.0"
    GROOVY_EXTENSIONS = {".groovy", ".Jenkinsfile"}
    CONFIG_EXTENSIONS = {".yaml", ".yml", ".json", ".env", ".properties"}
    SLEEP_BETWEEN_CALLS = 0.3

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
            "pipeline_inventory": [],
            "shared_library": {},
            "pattern_analysis": {},
            "environment_config": {},
        }

        print("\n[1/2] Analisi ops-code-n1...")
        ops_code = self._extract_repo("ops-code-n1", "develop")
        result["repos"]["ops-code-n1"] = ops_code

        print("\n[2/2] Analisi ops-config-vde...")
        ops_config = self._extract_repo("ops-config-vde", "develop")
        result["repos"]["ops-config-vde"] = ops_config

        print("\nAnalisi pattern e struttura...")
        all_groovy = ops_code.get("groovy_files", []) + ops_config.get("groovy_files", [])

        # calcola i conteggi globali necessari per la classificazione
        stage_sequence_counts = self._count_stage_sequences(all_groovy)
        groovy_call_counts = self._count_groovy_calls(all_groovy)

        result["pipeline_inventory"] = self._build_pipeline_inventory(
            ops_code, ops_config, stage_sequence_counts, groovy_call_counts
        )
        result["shared_library"] = self._extract_shared_library(ops_code)
        result["pattern_analysis"] = self._analyze_patterns(result["pipeline_inventory"])
        result["environment_config"] = self._extract_environment_config(ops_config)

        # salva analisi completa
        output_path = os.path.join(self.data_dir, "discovery_result.json")
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2, default=str)

        # salva mapping GitHub Actions separato
        self._write_github_mapping(result, self.data_dir)

        # riepilogo per tipo
        types = Counter(p["github_mapping"]["type"] for p in result["pipeline_inventory"])
        print(f"\n{'='*50}")
        print(f"Discovery completato!")
        print(f"  Pipeline trovate:        {len(result['pipeline_inventory'])}")
        print(f"    - composite_action:    {types.get('composite_action', 0)}")
        print(f"    - reusable_workflow:   {types.get('reusable_workflow', 0)}")
        print(f"    - workflow:            {types.get('workflow', 0)}")
        print(f"  Shared lib functions:    {len(result['shared_library'])}")
        print(f"  Pattern identificati:    {len(result['pattern_analysis'])}")
        print(f"  Config ambienti:         {len(result['environment_config'])}")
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
                resp = requests.get(url, auth=self.auth, timeout=30)
                if resp.status_code == 429:
                    wait = 5 * (2 ** attempt)
                    print(f"  [RATE LIMIT] aspetto {wait}s...")
                    time.sleep(wait)
                    continue
                resp.raise_for_status()
                return resp.json()
            except requests.exceptions.HTTPError as e:
                if attempt < max_retries - 1:
                    time.sleep(5 * (2 ** attempt))
                else:
                    raise e
        return {}

    def _get_text(self, url: str, max_retries: int = 5) -> str:
        time.sleep(self.SLEEP_BETWEEN_CALLS)
        for attempt in range(max_retries):
            try:
                resp = requests.get(url, auth=self.auth, timeout=30)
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
        content = self._read_file_local(repo, path)
        if content:
            return content
        return self._read_file_remote(repo, commit_hash, path)

    # ------------------------------------------------------------------
    # METODI PRIVATI — ESTRAZIONE REPO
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
        """
        Conta quante pipeline hanno la stessa identica sequenza di stage.
        Usato per identificare i candidati Reusable Workflow.
        """
        sequences = []
        for f in all_groovy:
            stages = tuple(f.get("parsed", {}).get("stages", []))
            if stages:
                sequences.append(stages)
        return Counter(sequences)

    def _count_groovy_calls(self, all_groovy: list) -> Counter:
        """
        Conta quante volte ogni file Groovy viene chiamato da altri Groovy.
        Usato per identificare i candidati Composite Action.
        """
        call_counts = Counter()
        for f in all_groovy:
            content = f.get("content", "")
            # cerca chiamate a file Groovy per nome (senza estensione)
            for other_f in all_groovy:
                other_name = os.path.basename(other_f["path"]).replace(".groovy", "")
                if other_name in content and other_f["path"] != f["path"]:
                    call_counts[other_f["path"]] += 1
        return call_counts

    def _classify_github_type(
        self,
        content: str,
        path: str,
        stage_sequence_counts: Counter,
        groovy_call_counts: Counter
    ) -> str:
        """
        Classifica ogni Groovy in:
        - composite_action  : funzione riutilizzabile chiamata come step
        - reusable_workflow : sequenza di stage identica in 3+ pipeline
        - workflow          : pipeline specifica non riutilizzata

        Regole in ordine di priorita':
        1. Sta in sharedlib/vars/       → composite_action (sempre)
        2. Ha def call()                → composite_action
        3. Viene chiamato in 3+ pipeline→ composite_action
        4. Stessa sequenza stage 3+ volte→ reusable_workflow
        5. Altrimenti                   → workflow
        """

        # Regola 1 — shared library
        if "sharedlib/vars" in path:
            return "composite_action"

        # Regola 2 — funzione con def call()
        if "def call(" in content:
            return "composite_action"

        # Regola 3 — viene chiamato come funzione da 3+ altri Groovy
        if groovy_call_counts.get(path, 0) >= 3:
            return "composite_action"

        # Regola 4 — stessa sequenza di stage in 3+ pipeline
        stages = tuple(self._extract_stages(content))
        if stages and stage_sequence_counts.get(stages, 0) >= 3:
            return "reusable_workflow"

        # Regola 5 — workflow normale
        return "workflow"

    # ------------------------------------------------------------------
    # METODI PRIVATI — ANALISI
    # ------------------------------------------------------------------

    def _build_pipeline_inventory(
        self,
        ops_code: dict,
        ops_config: dict,
        stage_sequence_counts: Counter,
        groovy_call_counts: Counter
    ) -> list:
        inventory = []
        all_groovy = ops_code.get("groovy_files", []) + ops_config.get("groovy_files", [])

        for f in all_groovy:
            parsed = f.get("parsed", {})
            path = f["path"]
            content = f.get("content", "")

            # classificazione GitHub Actions
            github_type = self._classify_github_type(
                content, path, stage_sequence_counts, groovy_call_counts
            )

            # dominio applicativo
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

            # path GitHub suggerito in base al tipo
            name = os.path.basename(path).replace(".groovy", "")
            if github_type == "composite_action":
                converted_path = f".github/actions/{name}/action.yml"
            elif github_type == "reusable_workflow":
                converted_path = f".github/workflows/{name}.yml"
            else:
                converted_path = f".github/workflows/{name}.yml"

            inventory.append({
                "groovy_path": path,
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
                "github_mapping": {
                    "type": github_type,
                    "suggested_name": name,
                    "converted_path": converted_path,
                    "classification_reason": self._classification_reason(
                        content, path, stage_sequence_counts, groovy_call_counts
                    )
                }
            })

        return inventory

    def _classification_reason(
        self,
        content: str,
        path: str,
        stage_sequence_counts: Counter,
        groovy_call_counts: Counter
    ) -> str:
        """Spiega perche' un Groovy e' stato classificato in un certo modo."""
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
        environments = ["int1", "int2", "int3", "uat", "dr"]
        for env in environments:
            env_files = [f for f in ops_config.get("files", []) if env in f.lower()]
            config[env] = {
                "files": env_files,
                "helm_files": [f for f in env_files if "helm" in f.lower()],
                "docker_files": [f for f in env_files if "docker" in f.lower()],
                "azure_files": [f for f in env_files if "azure" in f.lower()],
                "github_mapping": {
                    "environment_name": env,
                    "protection_rules": "required_reviewers" if env in ["uat", "dr"] else "none",
                }
            }
        return config


    def _write_github_mapping(self, result: dict, output_dir: str):
        """
        Scrive un file separato con solo il mapping GitHub Actions.
        Piu' leggibile e immediato rispetto al discovery_result.json completo.
        """
        inventory = result.get("pipeline_inventory", [])
        shared_lib = result.get("shared_library", {})
        environment_config = result.get("environment_config", {})

        mapping = {
            "composite_actions": [],
            "reusable_workflows": [],
            "workflows": [],
            "shared_library": [],
            "environments": {},
        }

        # pipeline inventory
        for item in inventory:
            gm = item.get("github_mapping", {})
            entry = {
                "source": item["groovy_path"],
                "target": gm.get("converted_path", ""),
                "reason": gm.get("classification_reason", ""),
                "domain": item.get("domain", ""),
                "stages": item.get("stages", []),
                "credentials_used": item.get("credentials_used", []),
                "has_qa_approval": item.get("has_qa_approval", False),
                "uses_kubernetes": item.get("uses_kubernetes", False),
                "uses_azure": item.get("uses_azure", False),
                "notification_type": item.get("notification_type", "none"),
            }
            t = gm.get("type", "workflow")
            if t == "composite_action":
                mapping["composite_actions"].append(entry)
            elif t == "reusable_workflow":
                mapping["reusable_workflows"].append(entry)
            else:
                mapping["workflows"].append(entry)

        # shared library
        for func_name, data in shared_lib.items():
            mapping["shared_library"].append({
                "function": func_name,
                "source": data["path"],
                "target": data["github_mapping"]["suggested_path"],
                "credentials_used": data.get("credentials_used", []),
                "env_variables": data.get("env_variables", []),
            })

        # environments
        for env, data in environment_config.items():
            mapping["environments"][env] = {
                "protection_rules": data["github_mapping"]["protection_rules"],
                "helm_files": data.get("helm_files", []),
                "azure_files": data.get("azure_files", []),
            }

        # summary
        mapping["summary"] = {
            "total_pipelines": len(inventory),
            "composite_actions": len(mapping["composite_actions"]),
            "reusable_workflows": len(mapping["reusable_workflows"]),
            "workflows": len(mapping["workflows"]),
            "shared_library_functions": len(mapping["shared_library"]),
            "environments": len(mapping["environments"]),
        }

        output_path = os.path.join(output_dir, "github_mapping.json")
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(mapping, f, indent=2, default=str)

        print(f"  [OK] github_mapping.json -> {output_path}")
        return mapping