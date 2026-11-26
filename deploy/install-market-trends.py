"""Deploy the independently tested market trend endpoint with rollback."""
import ast
import hashlib
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

root = Path('/home/ubuntu/RearEnd')
stage = root / '.trend-stage-20261112'
route = root / 'API/routes/market.py'
trend = root / 'Market/trends.py'
expected = '5f35f41913871bc03092ef02164c96c7b6e05e628be41aee10946ad44ac05394'
if hashlib.sha256(route.read_bytes()).hexdigest() != expected or trend.exists():
    raise RuntimeError('Online market files changed; inspect before deployment')
for name in ('market.py', 'trends.py'):
    ast.parse((stage / name).read_text(encoding='utf-8'))
backup = root / '.market-backups' / ('trend-' + time.strftime('%Y%m%d-%H%M%S'))
backup.mkdir(parents=True); shutil.copy2(route, backup / 'market.py')

def install(source, destination):
    tmp = destination.with_name(destination.name + '.trend-new')
    shutil.copyfile(source, tmp); tmp.chmod(0o644); tmp.replace(destination)

def healthy():
    try:
        with urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=5) as response:
            return response.status == 200
    except (OSError, urllib.error.URLError):
        return False

try:
    install(stage / 'trends.py', trend)
    install(stage / 'market.py', route)
    subprocess.run(['systemctl', 'restart', 'rear-end.service'], check=True)
    for _ in range(45):
        if healthy():
            print('DEPLOYED; health passed; backup:', backup, flush=True)
            break
        time.sleep(2)
    else:
        raise RuntimeError('Backend health did not recover')
except BaseException:
    install(backup / 'market.py', route)
    subprocess.run(['systemctl', 'restart', 'rear-end.service'], check=False)
    print('ROLLBACK restored previous market route; backup:', backup, flush=True)
    raise
