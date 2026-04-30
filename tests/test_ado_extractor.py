import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from dotenv import load_dotenv
from source.ado_extractor import ADOExtractor

load_dotenv()

token = os.getenv("ADO_TOKEN")
org = os.getenv("ADO_ORG")
project = os.getenv("ADO_PROJECT")

print(f"Estrazione da ADO:")
print(f"  Org: {org}")
print(f"  Project: {project}")
print("-" * 40)

extractor = ADOExtractor(token, org, project)
extractor.extract_all()

print("-" * 40)
print("Done")

