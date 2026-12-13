"""Install a reviewed local copy. Never replace a different existing skill."""
import argparse
import os
import shutil
from pathlib import Path

def install(target, source):
    folders = sorted(p for p in source.iterdir() if (p/'SKILL.md').is_file())
    if not folders:
        raise SystemExit("未找到技能")
    target = target.expanduser().resolve()
    conflicts = []
    new = []
    for folder in folders:
        dest = target / folder.name
        if dest.is_symlink():
            conflicts.append(folder.name)
        elif not dest.exists():
            new.append(folder)
        elif any(not (dest / f.relative_to(folder)).is_file() or
                 (dest / f.relative_to(folder)).read_bytes() != f.read_bytes()
                 for f in folder.rglob('*') if f.is_file()):
            conflicts.append(folder.name)
    if conflicts:
        raise SystemExit('已有不同版本，未覆盖。请先核对 ' + ', '.join(conflicts))
    target.mkdir(parents=True, exist_ok=True)
    for folder in new:
        shutil.copytree(folder, target / folder.name)
    print(f'{target} 共 {len(folders)} 项，本次新增 {len(new)} 项')

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', type=Path, nargs='?',
                        default=Path(os.environ.get('CODEX_HOME') or '~/.codex')/'skills')
    install(parser.parse_args().target, Path(__file__).resolve().parent/'skills')
