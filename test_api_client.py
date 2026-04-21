from utils.api_client import APIClient
from dotenv import load_dotenv
import os

load_dotenv()

GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")
GITHUB_ORG = os.getenv("GITHUB_ORG")

gh = APIClient("https://api.github.com", GITHUB_TOKEN, "bearer")

# Test 1 - lista org
print("\n--- TEST 1: Lista org ---")
data = gh.get("user/orgs")
for org in data:
    print(f"  - {org['login']}")

# Test 2 - lista repo della org
print("\n--- TEST 2: Lista repo ---")
data = gh.get(f"orgs/{GITHUB_ORG}/repos", params={"per_page": 77})
for repo in data:
    print(f"  - {repo['name']}")

# Test 3 - lista environments
print("\n--- TEST 3: Environments ---")
data = gh.get(f"repos/{GITHUB_ORG}/alpitour-blue-green/environments")
for env in data["environments"]:
    print(f"  - {env['name']}")

# Test 4 - lista variables repo
print("\n--- TEST 4: Variables repo ---")
data = gh.get(f"repos/{GITHUB_ORG}/alpitour-blue-green/actions/variables")
for var in data.get("variables", []):
    print(f"  - {var['name']} = {var['value']}")

# Test 5 - lista secrets repo
print("\n--- TEST 5: Secrets repo ---")
data = gh.get(f"repos/{GITHUB_ORG}/alpitour-blue-green/actions/secrets")
for secret in data.get("secrets", []):
    print(f"  - {secret['name']}")

