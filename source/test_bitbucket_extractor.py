import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from dotenv import load_dotenv
from source.bitbucket_extractor import BitbucketExtractor

load_dotenv()

workspace = os.getenv("BITBUCKET_WORKSPACE")
user = os.getenv("BITBUCKET_USER")

print("Estrazione da Bitbucket:")
print(f"  Workspace: {workspace}")
print(f"  User: {user}")
print("-" * 40)

extractor = BitbucketExtractor()
extractor.extract_all()

print("-" * 40)
print("Done")
