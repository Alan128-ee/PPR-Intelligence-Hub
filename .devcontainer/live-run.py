"""Разовый LIVE оператором Codespaces; не используется автозапуском или HTTP API."""
import argparse
import json
import os
import subprocess
from pathlib import Path


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--authorize-stage09',action='store_true',required=True)
    parser.add_argument('--path',choices=['/chat/completions','/v1/tools/search','/v1/tools/fetch'])
    parser.add_argument('--input-file',type=Path)
    parser.add_argument('--seal',action='store_true')
    args=parser.parse_args()
    if not args.seal and (not args.input_file or not args.path):parser.error('Нужны --path и --input-file.')
    root=Path(__file__).resolve().parents[1]
    allowed=('PATH','HOME','USER','LANG','DOCKER_HOST','DOCKER_CONTEXT','DOCKER_CONFIG','XDG_RUNTIME_DIR')
    env={key:os.environ[key] for key in allowed if key in os.environ}
    if args.seal:
        subprocess.run(['bash','.devcontainer/compose.sh','exec','-T','backend','python','-m','backend.live_pilot',
                        '--authorize-stage09','--seal'],cwd=root,env=env,check=True);return
    payload=json.loads(args.input_file.read_text(encoding='utf-8'))
    from_path=root/'.local/codespaces/live-compose.yaml'
    from_path.parent.mkdir(parents=True,exist_ok=True)
    from_path.write_text('services:\n  backend:\n    networks: !override [demo, live_egress]\nnetworks:\n  live_egress:\n    driver: !reset null\n    external: true\n    name: ppr-stage09-egress\n')
    created=False
    if subprocess.run(['docker','network','inspect','ppr-stage09-egress'],cwd=root,env=env,capture_output=True).returncode:
        subprocess.run(['docker','network','create','ppr-stage09-egress'],cwd=root,env=env,check=True,capture_output=True);created=True
    try:
        command=['docker','compose','--env-file','.local/codespaces/runtime.env','-p','ppr-codespaces',
            '-f','compose.yaml','-f','compose.codespaces.yaml','-f',str(from_path),'run','--rm','-T','--no-deps','backend',
            'python','-m','backend.live_pilot','--authorize-stage09','--path',args.path]
        result=subprocess.run(command,input=json.dumps(payload),text=True,cwd=root,env=env)
        raise SystemExit(result.returncode)
    finally:
        if created: subprocess.run(['docker','network','rm','ppr-stage09-egress'],cwd=root,env=env,capture_output=True)


if __name__=='__main__':main()
