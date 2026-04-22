import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from requests.auth import HTTPBasicAuth
import urllib3
import time

urllib3.disable_warnings()


class APIClient:
    """
    Client HTTP generico condiviso.
    Supporta GitHub (bearer) e ADO (basic).
    Gestisce retry, backoff esponenziale e rate limit.
    """

    NON_RETRYABLE = {
        401: "Token non valido o scaduto",
        403: "Permessi insufficienti",
        404: "Risorsa non trovata",
        422: "Dati non validi"
    }

    RETRYABLE = [429, 500, 502, 503]

    def __init__(
        self,
        base_url: str,
        token: str,
        auth_type: str = "bearer",
        max_retries: int = 3,
        backoff_factor: float = 1.0,
        timeout: tuple = (10, 30)
    ):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.auth_type = auth_type
        self.timeout = timeout
        self.session = self._build_session(max_retries, backoff_factor)

    # ------------------------------------------------------------------
    # METODI PRIVATI
    # ------------------------------------------------------------------

    def _build_session(self, max_retries: int, backoff_factor: float) -> requests.Session:
        session = requests.Session()
        retry = Retry(
            total=max_retries,
            backoff_factor=backoff_factor,
            status_forcelist=self.RETRYABLE,
            allowed_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            raise_on_status=False
        )
        adapter = HTTPAdapter(max_retries=retry)
        session.mount("https://", adapter)
        session.mount("http://", adapter)
        return session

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

    def _handle_rate_limit(self, response: requests.Response):
        remaining = response.headers.get("X-RateLimit-Remaining")
        reset_time = response.headers.get("X-RateLimit-Reset")
        if remaining is not None and int(remaining) < 10:
            if reset_time:
                wait = int(reset_time) - int(time.time())
                if wait > 0:
                    print(f"  [RATE LIMIT] Remaining: {remaining} — aspetto {wait}s")
                    time.sleep(wait)

    def _handle_response(self, response: requests.Response, method: str):
        self._log(method, response.url, response.status_code)
        self._handle_rate_limit(response)
        if response.status_code in [200, 201]:
            return response.json() if response.text else {}
        if response.status_code == 204:
            return True
        error_msg = self.NON_RETRYABLE.get(response.status_code)
        if error_msg:
            print(f"  [ERROR {response.status_code}] {error_msg}")
            return None
        print(f"  [ERROR] Inatteso {response.status_code}: {response.text}")
        return None

    def _build_url(self, endpoint: str) -> str:
        return f"{self.base_url}/{endpoint.lstrip('/')}"

    # ------------------------------------------------------------------
    # METODI PUBBLICI
    # ------------------------------------------------------------------

    def get(self, endpoint: str, params: dict = None) -> dict | None:
        url = self._build_url(endpoint)
        response = self.session.get(
            url,
            headers=self._get_headers(),
            auth=self._get_auth(),
            params=params,
            verify=False,
            timeout=self.timeout
        )
        return self._handle_response(response, "GET")

    def post(self, endpoint: str, body: dict = None) -> dict | None:
        url = self._build_url(endpoint)
        response = self.session.post(
            url,
            headers=self._get_headers(),
            auth=self._get_auth(),
            json=body or {},
            verify=False,
            timeout=self.timeout
        )
        return self._handle_response(response, "POST")

    def put(self, endpoint: str, body: dict = None) -> dict | None:
        url = self._build_url(endpoint)
        response = self.session.put(
            url,
            headers=self._get_headers(),
            auth=self._get_auth(),
            json=body or {},
            verify=False,
            timeout=self.timeout
        )
        return self._handle_response(response, "PUT")

    def patch(self, endpoint: str, body: dict = None) -> dict | None:
        url = self._build_url(endpoint)
        response = self.session.patch(
            url,
            headers=self._get_headers(),
            auth=self._get_auth(),
            json=body or {},
            verify=False,
            timeout=self.timeout
        )
        return self._handle_response(response, "PATCH")

    def delete(self, endpoint: str) -> bool:
        url = self._build_url(endpoint)
        response = self.session.delete(
            url,
            headers=self._get_headers(),
            auth=self._get_auth(),
            verify=False,
            timeout=self.timeout
        )
        result = self._handle_response(response, "DELETE")
        return result is not None

    