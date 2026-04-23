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
        
        repos = project_data['repos_per_prj'].get(project, [])
        print(f"  Repos trovate:        {len(repos)}")
        print(f"  Repos con env:        {len(project_data['repos_env'])}")
        print(f"  Repos con variables:  {len(project_data['repos_var'])}")
        print(f"  Repos con secrets:    {len(project_data['repos_secrets'])}")
        
        print(f"\n  Dettaglio repos:")
        for repo in repos:
            n_env = len(project_data['repos_env'].get(repo, []))
            n_var = len(project_data['repos_var'].get(repo, []))
            n_sec = len(project_data['repos_secrets'].get(repo, []))
            print(f"    - {repo}: {n_env} env, {n_var} vars, {n_sec} secrets")