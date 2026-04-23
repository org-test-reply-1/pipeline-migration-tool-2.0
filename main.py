import sys
import os
import argparse
from dotenv import load_dotenv

load_dotenv()

GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")
GITHUB_ORG = os.getenv("GITHUB_ORG")

from destination.pipeline_data_reader import PipelineDataReader
from destination.github_setter import GitHubSetter


def main():
    parser = argparse.ArgumentParser(
        description="Migra pipeline da ADO a GitHub Actions"
    )
    parser.add_argument("--org", required=True, help="Nome organizzazione ADO — es. ClusterAzureIT")
    parser.add_argument("--project", required=False, default=None, help="Nome project ADO — es. Alpitour (opzionale)")
    parser.add_argument("--dry-run", action="store_true", help="Simula la migrazione senza creare niente su GitHub")
    args = parser.parse_args()

    print(f"\n{'='*60}")
    print(f"pipeline-migration-tool")
    print(f"{'='*60}")
    print(f"  ADO Org:     {args.org}")
    print(f"  ADO Project: {args.project or 'tutti'}")
    print(f"  GitHub Org:  {GITHUB_ORG}")
    print(f"  Dry run:     {args.dry_run}")
    print(f"{'='*60}\n")

    # Step 1 — leggi i CSV e costruisci le strutture dati
    print("[STEP 1] Lettura CSV...")
    reader = PipelineDataReader("data", args.org, args.project)
    data = reader.build()

    # Step 2 — setta tutto su GitHub
    print("\n[STEP 2] Migrazione su GitHub...")
    setter = GitHubSetter(GITHUB_TOKEN, GITHUB_ORG)

    for org, projects in data.items():
        for project, project_data in projects.items():

            repos = project_data["repos_per_prj"].get(project, [])
            print(f"\n--- Migrazione {org}/{project} — {len(repos)} repos ---")

            for repo in repos:
                print(f"\n  [REPO] {repo}")

                if args.dry_run:
                    print(f"    [DRY RUN] create_repo({repo})")
                else:
                    setter.create_repo(repo)

                # crea environments
                envs = project_data["repos_env"].get(repo, [])
                for env in envs:
                    if args.dry_run:
                        print(f"    [DRY RUN] create_environment({repo}, {env})")
                    else:
                        setter.create_environment(repo, env)

                # crea variables
                variables = project_data["repos_var"].get(repo, [])
                for var in variables:
                    if var["level"] == "repo":
                        if args.dry_run:
                            print(f"    [DRY RUN] create_repo_variable({repo}, {var['name']})")
                        else:
                            setter.create_repo_variable(repo, var["name"], var["value"])
                    elif var["level"] == "environment" and var["env_name"]:
                        if args.dry_run:
                            print(f"    [DRY RUN] create_env_variable({repo}, {var['env_name']}, {var['name']})")
                        else:
                            setter.create_env_variable(repo, var["env_name"], var["name"], var["value"])

                # crea secrets — solo il nome, valore da inserire manualmente
                secrets = project_data["repos_secrets"].get(repo, [])
                for secret in secrets:
                    print(f"    [SKIP] Secret {secret['name']} — inserire valore manualmente su GitHub")

    print(f"\n{'='*60}")
    print("Migrazione completata!")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()




