import sys
import os
import argparse
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from destination.pipeline_data_reader import PipelineDataReader

parser = argparse.ArgumentParser(description="Legge i CSV e costruisce le strutture dati")
parser.add_argument("--org", required=True, help="Nome organizzazione — es. ClusterAzureIT")
parser.add_argument("--project", required=False, default=None, help="Nome project — es. Alpitour (opzionale)")
args = parser.parse_args()

reader = PipelineDataReader("data", args.org, args.project)
data = reader.build()

for org, projects in data.items():
    for project, project_data in projects.items():
        print(f"\n{'='*60}")
        print(f"ORG: {org} | PROJECT: {project}")
        print(f"{'='*60}")
        print(f"\nREPOS: {project_data['repos_per_prj']}")
        print(f"\nENVIRONMENTS: {project_data['repos_env']}")
        print(f"\nVARIABLES: {project_data['repos_var']}")
        print(f"\nSECRETS: {project_data['repos_secrets']}")
        