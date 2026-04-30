import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from dotenv import load_dotenv
from source.bitbucket_extractor import BitbucketExtractor

load_dotenv()

workspace = os.getenv("BITBUCKET_WORKSPACE")
user      = os.getenv("BITBUCKET_USER")
token     = os.getenv("BITBUCKET_TOKEN")

print(f"Workspace: {workspace}")
print(f"User: {user}")

extractor = BitbucketExtractor(workspace, user, token)
extractor.extract_all()
