import os
import json
import xml.etree.ElementTree as ET
import urllib3
import requests
from requests.auth import HTTPBasicAuth
from dotenv import load_dotenv

load_dotenv()
urllib3.disable_warnings()


class JenkinsExtractor:
    """
    Estrae tutte le informazioni da Jenkins via REST API.
    Output: JSON strutturato in data/jenkins/{jenkins_host}/discovery_result.json

    Uso:
        extractor = JenkinsExtractor(url, user, token)
        extractor.extract_all()
    """

    def __init__(self, url: str, user: str, token: str):
        self.url = url.rstrip("/")
        self.auth = HTTPBasicAuth(user, token)

        # cartella output — es. data/jenkins/jenkins-n1.luxgroup.net/
        host = self.url.replace("https://", "").replace("http://", "").split("/")[0]
        self.data_dir = os.path.join("data", "jenkins", host)
        os.makedirs(self.data_dir, exist_ok=True)

    # ------------------------------------------------------------------
    # METODO PRINCIPALE
    # ------------------------------------------------------------------

    def extract_all(self):
        print(f"\nDiscovery Jenkins: {self.url}")
        print(f"Output: {self.data_dir}")
        print("-" * 50)

        result = {
            "source": "jenkins",
            "url": self.url,
            "jobs": [],
            "credentials": [],
            "plugins": [],
            "nodes": [],
            "shared_libraries": []
        }

        print("[1/5] Raccolta lista job...")
        jobs = self._get_all_jobs()
        print(f"  → Trovati {len(jobs)} job")

        print("[2/5] Download config.xml per ogni job...")
        for i, job in enumerate(jobs):
            print(f"  [{i+1}/{len(jobs)}] {job['path']}")
            try:
                config_xml = self._get_job_config(job["path"])
                job["parsed"] = self._parse_job_config(config_xml)

                # salva il config.xml
                safe_name = job["path"].replace("/", "__")
                xml_path = os.path.join(self.data_dir, f"{safe_name}.config.xml")
                with open(xml_path, "w", encoding="utf-8") as f:
                    f.write(config_xml)

            except Exception as e:
                print(f"    [WARN] Errore config.xml: {e}")
                job["parsed"] = {"type": "unknown", "error": str(e)}

        result["jobs"] = jobs

        print("[3/5] Raccolta credenziali globali...")
        result["credentials"] = self._get_global_credentials()
        print(f"  → Trovate {len(result['credentials'])} credenziali")

        print("[4/5] Raccolta plugin installati...")
        result["plugins"] = self._get_plugins()
        print(f"  → Trovati {len(result['plugins'])} plugin")

        print("[5/5] Raccolta nodi e JCasC...")
        result["nodes"] = self._get_nodes()
        print(f"  → Trovati {len(result['nodes'])} nodi")

        jcasc = self._get_jcasc()
        if jcasc:
            jcasc_path = os.path.join(self.data_dir, "jcasc_export.yaml")
            with open(jcasc_path, "w", encoding="utf-8") as f:
                f.write(jcasc)
            print(f"  → JCasC esportato in {jcasc_path}")
            result["shared_libraries"] = self._extract_shared_libraries(jcasc)
            print(f"  → Trovate {len(result['shared_libraries'])} shared libraries")
        else:
            print("  → JCasC non disponibile")

        # salva risultato completo
        output_path = os.path.join(self.data_dir, "discovery_result.json")
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2, default=str)

        print(f"\n{'='*50}")
        print(f"Discovery completato!")
        print(f"  Job trovati:         {len(result['jobs'])}")
        print(f"  Credenziali:         {len(result['credentials'])}")
        print(f"  Plugin:              {len(result['plugins'])}")
        print(f"  Nodi:                {len(result['nodes'])}")
        print(f"  Shared Libraries:    {len(result['shared_libraries'])}")
        print(f"  Output:              {output_path}")
        print(f"{'='*50}")

        return result

    # ------------------------------------------------------------------
    # METODI PRIVATI — JOB
    # ------------------------------------------------------------------

    def _get(self, endpoint: str, params: dict = None) -> dict:
        """Chiamata GET con gestione errori"""
        url = f"{self.url}/{endpoint.lstrip('/')}"
        resp = requests.get(url, auth=self.auth, params=params, verify=False, timeout=30)
        resp.raise_for_status()
        return resp

    def _get_all_jobs(self) -> list:
        """Recupera tutti i job ricorsivamente inclusi quelli nelle folder"""
        resp = self._get("api/json", params={
            "tree": "jobs[name,url,_class,color,jobs[name,url,_class,color,jobs[name,url,_class,color,jobs[name,url,_class,color]]]]"
        })

        all_jobs = []

        def flatten(jobs, parent_path=""):
            for job in jobs:
                job_class = job.get("_class", "")
                job_path = f"{parent_path}/{job['name']}" if parent_path else job["name"]

                if "Folder" in job_class or "OrganizationFolder" in job_class:
                    flatten(job.get("jobs", []), job_path)
                else:
                    all_jobs.append({
                        "name": job["name"],
                        "path": job_path,
                        "url": job["url"],
                        "class": job_class,
                        "color": job.get("color", ""),
                        "active": job.get("color", "") not in ["disabled", "aborted"],
                    })

        flatten(resp.json().get("jobs", []))
        return all_jobs

    def _get_job_config(self, job_path: str) -> str:
        """Scarica il config.xml di un job"""
        url_path = "/job/".join(job_path.split("/"))
        resp = requests.get(
            f"{self.url}/job/{url_path}/config.xml",
            auth=self.auth,
            verify=False,
            timeout=30
        )
        resp.raise_for_status()
        return resp.text

    def _parse_job_config(self, config_xml: str) -> dict:
        """Estrae informazioni strutturate dal config.xml"""
        try:
            root = ET.fromstring(config_xml)

            # tipo job
            job_type = "freestyle"
            if root.tag in ["flow-definition", "org.jenkinsci.plugins.workflow.job.WorkflowJob"]:
                job_type = "pipeline"
            elif "Multibranch" in root.tag:
                job_type = "multibranch"

            result = {"type": job_type}

            # repo SCM
            scm_url = root.findtext(".//scm//url") or root.findtext(".//remote")
            if scm_url:
                result["scm_url"] = scm_url

            # path del Jenkinsfile/Groovy
            script_path = root.findtext(".//scriptPath")
            if script_path:
                result["script_path"] = script_path

            # credenziali usate
            cred_ids = [e.text for e in root.findall(".//credentialsId") if e.text]
            result["credentials_used"] = list(set(cred_ids))

            # trigger cron
            cron = root.findtext(".//spec")
            if cron:
                result["cron_trigger"] = cron.strip()

            # parametri
            params = []
            for p in root.findall(".//parameterDefinitions/*"):
                param = {
                    "name": p.findtext("name", ""),
                    "type": p.tag.split(".")[-1],
                    "default": p.findtext("defaultValue", ""),
                    "description": p.findtext("description", ""),
                }
                params.append(param)
            if params:
                result["parameters"] = params

            # branch
            branch = root.findtext(".//branches/hudson.plugins.git.BranchSpec/name")
            if branch:
                result["branch"] = branch

            return result

        except ET.ParseError as e:
            return {"type": "unknown", "parse_error": str(e)}

    # ------------------------------------------------------------------
    # METODI PRIVATI — CREDENZIALI
    # ------------------------------------------------------------------

    def _get_global_credentials(self) -> list:
        """Recupera le credenziali globali — solo metadati, mai i valori"""
        try:
            resp = self._get(
                "credentials/store/system/domain/_/api/json",
                params={"depth": 2}
            )
            credentials = resp.json().get("credentials", [])
            return [
                {
                    "id": c.get("id"),
                    "type": c.get("_class", "").split(".")[-1],
                    "description": c.get("description", ""),
                    "display_name": c.get("displayName", ""),
                    "scope": "global"
                }
                for c in credentials
            ]
        except Exception as e:
            print(f"  [WARN] Credenziali non accessibili: {e}")
            return []

    # ------------------------------------------------------------------
    # METODI PRIVATI — PLUGIN
    # ------------------------------------------------------------------

    def _get_plugins(self) -> list:
        """Recupera tutti i plugin installati"""
        try:
            resp = self._get("pluginManager/api/json", params={"depth": 1})
            plugins = resp.json().get("plugins", [])
            return [
                {
                    "short_name": p["shortName"],
                    "long_name": p["longName"],
                    "version": p["version"],
                    "enabled": p.get("enabled", True),
                    "has_updates": p.get("hasUpdates", False)
                }
                for p in plugins
            ]
        except Exception as e:
            print(f"  [WARN] Plugin non accessibili: {e}")
            return []

    # ------------------------------------------------------------------
    # METODI PRIVATI — NODI
    # ------------------------------------------------------------------

    def _get_nodes(self) -> list:
        """Recupera tutti i nodi/agent con le loro label"""
        try:
            resp = self._get("computer/api/json", params={"depth": 1})
            computers = resp.json().get("computer", [])
            nodes = []
            for c in computers:
                name = c.get("displayName", "")
                if name == "Built-In Node":
                    continue
                labels = [l["name"] for l in c.get("assignedLabels", [])]
                nodes.append({
                    "name": name,
                    "labels": labels,
                    "offline": c.get("offline", False),
                    "num_executors": c.get("numExecutors", 1),
                    "description": c.get("description", ""),
                    "os": next((l for l in labels if l in ["linux", "windows", "mac"]), "unknown")
                })
            return nodes
        except Exception as e:
            print(f"  [WARN] Nodi non accessibili: {e}")
            return []

    # ------------------------------------------------------------------
    # METODI PRIVATI — JCASC E SHARED LIBRARIES
    # ------------------------------------------------------------------

    def _get_jcasc(self) -> str | None:
        """Esporta la configurazione Jenkins via JCasC (se disponibile)"""
        try:
            resp = requests.get(
                f"{self.url}/configuration-as-code/export",
                auth=self.auth,
                verify=False,
                timeout=30
            )
            if resp.status_code == 404:
                return None
            resp.raise_for_status()
            return resp.text
        except Exception:
            return None

    def _extract_shared_libraries(self, jcasc_yaml: str) -> list:
        """Estrae le shared libraries dal JCasC export"""
        try:
            import yaml
            config = yaml.safe_load(jcasc_yaml)
            libraries = (
                config.get("jenkins", {})
                .get("globalLibraries", {})
                .get("libraries", [])
            )
            result = []
            for lib in libraries:
                scm = (
                    lib.get("retriever", {})
                    .get("modernSCM", {})
                    .get("scm", {})
                    .get("git", {})
                )
                result.append({
                    "name": lib.get("name", ""),
                    "default_version": lib.get("defaultVersion", ""),
                    "git_url": scm.get("remote", ""),
                    "credentials_id": scm.get("credentialsId", ""),
                })
            return result
        except Exception as e:
            print(f"  [WARN] Errore parsing JCasC: {e}")
            return []