"""Install prepared Agent files with backups and automatic rollback on failed health."""
import hashlib
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

root = Path('/home/ubuntu/RearEnd')
stage = root / '.agent-stage-20261112'
backup = root / '.agent-backups' / ('agent-' + time.strftime('%Y%m%d-%H%M%S'))
expected = {
    root / 'API/main.py': '699459160a8d59cd94156c0f5181163642676d88ebe8a78a1724f3637ee1b7d2',
    root / 'Chat/deepseek.py': '8695bbf2beb85d2faf5d305bade7bf7b8b96351cd54fdfd35910078b077d60e1',
}
for file, digest in expected.items():
    if hashlib.sha256(file.read_bytes()).hexdigest() != digest:
        raise RuntimeError(f'Online file changed after preflight: {file}')
if (root / 'Agent').exists() or (root / 'API/routes/agent.py').exists():
    raise RuntimeError('Agent files already exist online; manual inspection required')
backup.mkdir(parents=True)
for file in expected:
    shutil.copy2(file, backup / (file.parent.name + '-' + file.name))

def install(source, target):
    tmp = target.with_name(target.name + '.agent-new')
    shutil.copyfile(source, tmp)
    tmp.chmod(0o644)
    tmp.replace(target)

def healthy():
    try:
        with urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=5) as response:
            return response.status == 200
    except (OSError, urllib.error.URLError):
        return False

try:
    agent = root / 'Agent'
    agent.mkdir(mode=0o755)
    install(stage / 'Agent/__init__.py', agent / '__init__.py')
    install(stage / 'Agent/service.py', agent / 'service.py')
    install(stage / 'agent_route.py', root / 'API/routes/agent.py')
    install(stage / 'deepseek_patched.py', root / 'Chat/deepseek.py')
    install(stage / 'main_patched.py', root / 'API/main.py')
    subprocess.run(['systemctl', 'restart', 'rear-end.service'], check=True)
    for _ in range(45):
        if healthy():
            print('DEPLOYED; health passed; backup:', backup)
            break
        time.sleep(2)
    else:
        raise RuntimeError('Backend health did not recover')
except BaseException:
    for file in expected:
        install(backup / (file.parent.name + '-' + file.name), file)
    subprocess.run(['systemctl', 'restart', 'rear-end.service'], check=False)
    print('ROLLBACK: original entry and AI client restored; backup:', backup)
    raise
