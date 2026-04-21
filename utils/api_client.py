import requests
from requests.auth import HTTPBasicAuth
import urllib3

urllib3.disable_warnings()


class APIClient:
    """
    Client HTTP generico condiviso.
    Wrappa le chiamate API indipendentemente dalla sorgente.
    Restituisce sempre un dizionario Python.

    Uso per GitHub:
        client = APIClient("https://api.github.com", token, auth_type="bearer")

    Uso per ADO:
        client = APIClient("https://dev.azure.com", token, auth_type="basic")
    """

    def __init__(self, base_url: str, token: str, auth_type: str = "bearer"):
        """
        base_url  : es. https://api.github.com
        token     : Personal Access Token
        auth_type : "bearer" per GitHub | "basic" per ADO
        """
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.auth_type = auth_type

    # ------------------------------------------------------------------
    # METODI PRIVATI
    # ------------------------------------------------------------------

    def _get_headers(self) -> dict:
        if self.auth_type == "bearer":
            return {
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "Content-Type": "application/json"
            }
        elif self.auth_type == "basic":
            return {
                "Content-Type": "application/json"
            }
        return {}

    def _get_auth(self):
        if self.auth_type == "basic":
            return HTTPBasicAuth("", self.token)
        return None

    def _log(self, method: str, url: str, status: int):
        print(f"[{method}] {url} -> {status}")

    def _handle_response(self, response: requests.Response, method: str) -> dict | bool | None:
        self._log(method, response.url, response.status_code)

        if response.status_code in [200, 201]:
            return response.json() if response.text else {}

        if response.status_code == 204:
            return True

        if response.status_code == 401:
            print(f"  [ERROR] Token non valido o scaduto")
            return None

        if response.status_code == 403:
            print(f"  [ERROR] Permessi insufficienti")
            return None

        if response.status_code == 404:
            print(f"  [ERROR] Risorsa non trovata: {response.url}")
            return None

        if response.status_code == 422:
            print(f"  [ERROR] Dati non validi: {response.text}")
            return None

        print(f"  [ERROR] Errore inatteso {response.status_code}: {response.text}")
        return None

    def _build_url(self, endpoint: str) -> str:
        return f"{self.base_url}/{endpoint.lstrip('/')}"

    # ------------------------------------------------------------------
    # METODI PUBBLICI
    # ------------------------------------------------------------------

    def get(self, endpoint: str, params: dict = None) -> dict | None:
        url = self._build_url(endpoint)
        response = requests.get(
            url,
            headers=self._get_headers(),
            auth=self._get_auth(),
            params=params,
            verify=False,
            timeout=30
        )
        return self._handle_response(response, "GET")

    def post(self, endpoint: str, body: dict = None) -> dict | None:
        url = self._build_url(endpoint)
        response = requests.post(
            url,
            headers=self._get_headers(),
            auth=self._get_auth(),
            json=body or {},
            verify=False,
            timeout=30
        )
        return self._handle_response(response, "POST")

    def put(self, endpoint: str, body: dict = None) -> dict | None:
        url = self._build_url(endpoint)
        response = requests.put(
            url,
            headers=self._get_headers(),
            auth=self._get_auth(),
            json=body or {},
            verify=False,
            timeout=30
        )
        return self._handle_response(response, "PUT")

    def patch(self, endpoint: str, body: dict = None) -> dict | None:
        url = self._build_url(endpoint)
        response = requests.patch(
            url,
            headers=self._get_headers(),
            auth=self._get_auth(),
            json=body or {},
            verify=False,
            timeout=30
        )
        return self._handle_response(response, "PATCH")

    def delete(self, endpoint: str) -> bool:
        url = self._build_url(endpoint)
        response = requests.delete(
            url,
            headers=self._get_headers(),
            auth=self._get_auth(),
            verify=False,
            timeout=30
        )
        result = self._handle_response(response, "DELETE")
        return result is not None