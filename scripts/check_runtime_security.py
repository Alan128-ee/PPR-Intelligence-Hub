"""Проверяет изоляцию контейнеров и отсутствие canary в сборке/логах. Только чтение."""
import argparse
import json
import subprocess


def check(project, context=None, cloud=False):
    docker = ['docker'] + (['--context', context] if context else [])
    def run(*args):
        result = subprocess.run(docker+list(args),check=True,capture_output=True,text=True)
        return result.stdout + (result.stderr if args and args[0]=='logs' else '')
    identifiers = run('ps', '-q', '--filter', 'label=com.docker.compose.project='+project).split()
    containers = json.loads(run('inspect', *identifiers))
    services = {item['Config']['Labels']['com.docker.compose.service']:item for item in containers}
    checked = []
    for name in ['backend', 'worker', 'beat', 'postgres', 'redis']:
        item=services[name]
        assert not item['HostConfig']['PortBindings'], name+' публикует порт'
        for network in item['NetworkSettings']['Networks']:
            assert json.loads(run('network','inspect',network))[0]['Internal'], name+' имеет внешний egress'
        checked.append(name+':internal_only')
    for name in ['frontend']+(['gateway'] if cloud else []):
        item=services[name]
        assert all(mount['Destination']!='/data' for mount in item.get('Mounts',[])), name+' монтирует данные'
        assert not any(value.split('=',1)[0] in ['PPR_DEEPSEEK_API_KEY','DEEPSEEK_API_KEY','PPR_CREDENTIAL_KEY']
                       for value in item['Config'].get('Env',[]))
        checked.append(name+':no_credentials_mount_or_env')
    for item in containers:
        assert not any(value.split('=',1)[0] in ['PPR_DEEPSEEK_API_KEY','DEEPSEEK_API_KEY','GH_TOKEN','GITHUB_TOKEN']
                       for value in item['Config'].get('Env',[])), 'Секрет попал в environment контейнера'
        for bindings in (item['HostConfig']['PortBindings'] or {}).values():
            assert all(binding['HostIp']=='127.0.0.1' for binding in bindings)
        logs=run('logs',item['Id'])
        # Проверяются именно значения учебных ключей, а не названия сценариев.
        assert not any(marker in logs for marker in ['fixture-security-', 'fixture-browser-provider-secret',
                       'fixture-codespaces-secret-persistence','fixture-persistence-provider-key','fixture-github-secrets-security-canary'])
    script = r"""const fs=require('fs');let count=0;function walk(p){for(const f of fs.readdirSync(p,{withFileTypes:true})){const n=p+'/'+f.name;if(f.isDirectory())walk(n);else{const s=fs.readFileSync(n,'utf8');if(/fixture-security-|fixture-browser-provider-secret|fixture-codespaces-secret-persistence|fixture-github-secrets-security-canary/.test(s))throw Error('Canary in frontend');count++;}}}walk('/app/.next/static');console.log(count);"""
    static_count=int(run('exec',services['frontend']['Id'],'node','-e',script).strip())
    assert services['backend']['Config']['User'] not in ('', 'root', '0')
    assert services['frontend']['Config']['User'] not in ('', 'root', '0')
    for item in containers:
        assert not any('docker.sock' in mount['Destination'] for mount in item.get('Mounts',[]))
    permissions = "from pathlib import Path; p=Path('/data/secret/credential.key'); exists=p.exists(); assert not exists or (p.stat().st_mode & 0o777 == 0o600 and p.parent.stat().st_mode & 0o777 == 0o700); print(exists)"
    key_present = run('exec',services['backend']['Id'],'python','-c',permissions).strip()=='True'

    return {'project':project,'checks':checked,'logs_clean':True,'frontend_static_files':static_count,'ports_loopback_only':True,'key_file_present':key_present,'key_permissions_checked':key_present}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project');parser.add_argument('--context');parser.add_argument('--cloud',action='store_true')
    args=parser.parse_args()
    print(json.dumps(check(args.project,args.context,args.cloud)))
