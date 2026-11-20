"""Приёмочные прогоны этапа 09 оператором Codespaces; общий предел $0.05 сохраняется."""
import argparse
import json
import os
import subprocess
from pathlib import Path

SCRIPT = """
import json,sys
from backend import db
from backend.live_pilot import report,PilotDenied
from backend.live_acceptance import run,publish
value=json.load(sys.stdin)
try:
    if sys.argv[1]=='status':
        with db.Sessions() as d: result=report(d)
    elif sys.argv[1]=='publish': result=publish(value['protocol'])
    else: result=run(value['protocol'],value['reference'],authorized=True,resume_remaining=value['resume'])
    print(json.dumps(result,ensure_ascii=False))
except Exception as error:
    print(str(error) if isinstance(error,PilotDenied) else 'Проверка остановлена; подробности скрыты.')
    raise SystemExit(1)
"""


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--authorize-stage09',action='store_true',required=True)
    action=parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--run',action='store_true')
    action.add_argument('--publish',action='store_true')
    action.add_argument('--status',action='store_true')
    parser.add_argument('--protocol',type=Path)
    parser.add_argument('--reference',type=Path)
    parser.add_argument('--resume-remaining',action='store_true',help='Только после проверки ready-ответов, никогда после uncertain.')
    args=parser.parse_args()
    if not args.status and not args.protocol:parser.error('Нужен --protocol.')
    if args.run and not args.reference:parser.error('Нужен --reference.')
    value={'resume':args.resume_remaining}
    for name in ('protocol','reference'):
        path=getattr(args,name)
        if path:
            if path.stat().st_size>50000:parser.error('Вход слишком велик.')
            value[name]=json.loads(path.read_text(encoding='utf-8'))
    root=Path(__file__).resolve().parents[1]
    allowed=('PATH','HOME','USER','LANG','DOCKER_HOST','DOCKER_CONTEXT','DOCKER_CONFIG','XDG_RUNTIME_DIR')
    env={key:os.environ[key] for key in allowed if key in os.environ}
    mode='run' if args.run else 'publish' if args.publish else 'status'
    created=False
    if args.run:
        network='ppr-stage09-egress'
        if subprocess.run(['docker','network','inspect',network],cwd=root,env=env,capture_output=True).returncode:
            subprocess.run(['docker','network','create',network],cwd=root,env=env,check=True,capture_output=True);created=True
        overlay=root/'.local/codespaces/live-compose.yaml'
        overlay.parent.mkdir(parents=True,exist_ok=True)
        overlay.write_text('services:\n  backend:\n    networks: !override [demo, live_egress]\nnetworks:\n  live_egress:\n    driver: !reset null\n    external: true\n    name: ppr-stage09-egress\n')
        command=['docker','compose','--env-file','.local/codespaces/runtime.env','-p','ppr-codespaces',
            '-f','compose.yaml','-f','compose.codespaces.yaml','-f',str(overlay),'run','--rm','-T','--no-deps','backend']
    else:command=['bash','.devcontainer/compose.sh','exec','-T','backend']
    try:
        result=subprocess.run(command+['python','-c',SCRIPT,mode],input=json.dumps(value),text=True,encoding='utf-8',cwd=root,env=env)
        raise SystemExit(result.returncode)
    finally:
        if created:subprocess.run(['docker','network','rm','ppr-stage09-egress'],cwd=root,env=env,capture_output=True)


if __name__=='__main__':main()
