import os
from dotenv import load_dotenv
from source.ado_extractor import ADOExtractor

load_dotenv()

token = os.getenv("ADO_TOKEN")
org = os.getenv("ADO_ORG")
project = os.getenv("ADO_PROJECT")

extractor = ADOExtractor(token, org, project)
extractor.extract_all()

print("Done")

# file can be tested with the following command
# python -m source.test_ado_extractor
