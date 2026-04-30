import argparse
import os
from dotenv import load_dotenv

load_dotenv()


def run_bitbucket(args):
    from source.bitbucket_extractor import BitbucketExtractor
    workspace = args.workspace
    print(f"[Bitbucket] Avvio estrazione workspace: {workspace}")
    extractor = BitbucketExtractor(
        workspace=workspace,
        user=os.getenv("BITBUCKET_USER"),
        token=os.getenv("BITBUCKET_TOKEN"),
    )
    extractor.extract_all()
    print(f"[Bitbucket] Estrazione completata → data/bitbucket/{workspace}/")


def run_jenkins(args):
    from source.jenkins_extractor import JenkinsExtractor
    url = args.url or os.getenv("JENKINS_URL")
    if not url:
        raise SystemExit("Errore: specifica --url oppure imposta JENKINS_URL nel .env")
    host = url.replace("https://", "").replace("http://", "").split("/")[0]
    print(f"[Jenkins] Avvio discovery: {url}")
    extractor = JenkinsExtractor(
        url=url,
        user=os.getenv("JENKINS_USER"),
        token=os.getenv("JENKINS_TOKEN"),
    )
    extractor.extract_all()
    print(f"[Jenkins] Discovery completata → data/jenkins/{host}/")


def run_ado(args):
    from source.ado_extractor import ADOExtractor
    org = args.org or os.getenv("ADO_ORG")
    project = args.project or os.getenv("ADO_PROJECT")
    if not org or not project:
        raise SystemExit("Errore: specifica --org e --project oppure imposta ADO_ORG e ADO_PROJECT nel .env")
    print(f"[ADO] Avvio estrazione org={org} project={project}")
    extractor = ADOExtractor(
        token=os.getenv("ADO_TOKEN"),
        org=org,
        project=project,
    )
    extractor.extract_all()
    print(f"[ADO] Estrazione completata → data/{org}/{project}/")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Pipeline Migration Tool — ADO/Jenkins/Bitbucket → GitHub Actions"
    )
    subparsers = parser.add_subparsers(dest="command")

    bb = subparsers.add_parser("bitbucket", help="Analisi pipeline Bitbucket/Jenkins Groovy")
    bb.add_argument(
        "--workspace",
        default=os.getenv("BITBUCKET_WORKSPACE", "luxottica_rona"),
        help="Nome workspace Bitbucket (default: BITBUCKET_WORKSPACE o luxottica_rona)",
    )
    bb.set_defaults(func=run_bitbucket)

    jk = subparsers.add_parser("jenkins", help="Discovery Jenkins via REST API")
    jk.add_argument(
        "--url",
        default=None,
        help="URL base Jenkins (es. https://jenkins.example.com). Fallback: JENKINS_URL nel .env",
    )
    jk.set_defaults(func=run_jenkins)

    ado = subparsers.add_parser("ado", help="Estrazione pipeline e variabili da Azure DevOps")
    ado.add_argument(
        "--org",
        default=None,
        help="Organizzazione ADO. Fallback: ADO_ORG nel .env",
    )
    ado.add_argument(
        "--project",
        default=None,
        help="Progetto ADO. Fallback: ADO_PROJECT nel .env",
    )
    ado.set_defaults(func=run_ado)

    args = parser.parse_args()
    if hasattr(args, "func"):
        args.func(args)
    else:
        parser.print_help()
