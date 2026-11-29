from hashlib import file_digest
from pathlib import Path
import re
import sys


VERSION = '4.3.0'
COMMIT_RESOURCE = 'accre-build-commit.txt'


def version_info():
    info = {'version': VERSION, 'commit': None, 'sha256': None}
    if not getattr(sys, 'frozen', False):
        return info
    try:
        commit = (Path(sys._MEIPASS) / COMMIT_RESOURCE).read_text(encoding='ascii').strip()
        if re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', commit):
            info['commit'] = commit
    except (OSError, UnicodeError):
        pass
    try:
        with Path(sys.executable).open('rb') as executable:
            info['sha256'] = file_digest(executable, 'sha256').hexdigest().upper()
    except OSError:
        pass
    return info
