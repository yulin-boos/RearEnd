"""Install an additional Nginx virtual host and request its certificate."""
import os
import shutil
import subprocess
from pathlib import Path

stage = Path('/home/ubuntu/RearEnd/.https-stage-20261112')
available = Path('/etc/nginx/sites-available/agri-platform')
enabled = Path('/etc/nginx/sites-enabled/agri-platform')
webroot = Path('/var/lib/agri-acme')
domain = 'agri.170-106-137-89.sslip.io'
if available.exists() or enabled.exists() or enabled.is_symlink():
    raise RuntimeError('Agriculture site already exists; inspect before changing it')


def reload_nginx():
    subprocess.run(['nginx', '-t'], check=True)
    subprocess.run(['systemctl', 'reload', 'nginx'], check=True)


def install_config(source):
    target = available.with_suffix('.pending')
    shutil.copyfile(source, target)
    target.chmod(0o644)
    os.replace(target, available)


try:
    webroot.mkdir(parents=True, exist_ok=True, mode=0o755)
    install_config(stage / 'agri-http.conf')
    enabled.symlink_to(available)
    reload_nginx()
    subprocess.run(['certbot', 'certonly', '--webroot', '-w', str(webroot), '-d', domain,
                    '--non-interactive', '--agree-tos', '--keep-until-expiring'], check=True)
    install_config(stage / 'agri-https.conf')
    reload_nginx()
    print('Agriculture HTTPS virtual host installed:', domain, flush=True)
except BaseException:
    # This script creates only these two site files; other hosts are untouched.
    enabled.unlink(missing_ok=True)
    available.unlink(missing_ok=True)
    subprocess.run(['nginx', '-t'], check=False)
    subprocess.run(['systemctl', 'reload', 'nginx'], check=False)
    print('The new virtual host was removed; existing sites remain configured.', flush=True)
    raise
