"""Read-only source/recipe assertions. Does not compile, install or run a service."""
import argparse
import ast
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'source'))
import product_namespace as names

BASE = '46c41294dc0cdae689ef5d3f6da0b96a92968e13'


def ddl(raw):
    return [n.value for n in ast.walk(ast.parse(raw))
            if isinstance(n, ast.Constant) and isinstance(n.value, str)
            and ('CREATE TABLE' in n.value or 'CREATE INDEX' in n.value)]


def verify(base):
    def prior(path):
        return subprocess.check_output(['git', 'show', base + ':' + path], cwd=ROOT)
    recipe_path = ROOT / 'packaging/windows/KOMI_Report_V5.iss'
    recipe = recipe_path.read_text(encoding='utf8')
    required = [f'AppId={{{{{names.INSTALLER_APP_ID}}}',
                f'DefaultDirName={{localappdata}}\\Programs\\{names.DISPLAY_NAME}\n',
                f'DefaultGroupName={names.DISPLAY_NAME}\n',
                f'#define AppUserModelId "{names.APP_USER_MODEL_ID}"',
                'PrivilegesRequired=lowest', 'DisableDirPage=yes', 'UsePreviousAppDir=no',
                'CloseApplications=no', 'RestartApplications=no',
                "if CompareText(Target, ExpandConstant('{localappdata}\\Programs\\KOMI Report V5.3')) <> 0 then",
                'else if DirExists(Target)']
    assert all(value in recipe for value in required), 'Unsafe or inconsistent installer recipe'
    forbidden = ['[Run]', '[Registry]', '[UninstallRun]', '[UninstallDelete]', '[InstallDelete]',
                 'PrivilegesRequiredOverridesAllowed', 'Exec(', 'ShellExec(', 'RegDelete',
                 'installer_shutdown', 'Stop-Service', 'schtasks', 'taskkill', 'DelTree(', 'RenameFile(']
    assert not any(value.casefold() in recipe.casefold() for value in forbidden), 'Unexpected lifecycle mutation'
    icons = recipe.split('[Icons]\n')[1].split('\n[Tasks]')[0]
    lines = [line for line in icons.splitlines() if line.startswith('Name:')]
    assert len(lines) == 4 and all(names.DISPLAY_NAME in line for line in lines)
    assert '9C32D937-21A5-4A3A-90AE-F0662E60F24A' not in recipe
    assert names.INSTALLER_APP_ID not in prior('packaging/windows/KOMI_Report_V5.iss').decode()
    database = (ROOT / 'source/database.py').read_bytes()
    assert ddl(prior('source/database.py')) == ddl(database), 'Database DDL changed'
    migrations = (ROOT / 'source/migrations.py').read_bytes().replace(b'\r\n', b'\n')
    assert prior('source/migrations.py') == migrations, 'Migration/version source changed'
    from services.collector_activation import collection_permitted
    from services.update_service import TRUSTED_POLICY_SHA256, configured_policy
    assert collection_permitted() is False
    assert TRUSTED_POLICY_SHA256 is None and configured_policy() is None
    return {'base': base, 'ddl_literals': len(ddl(database)), 'schema_unchanged': True,
            'migrations_sha256_lf': hashlib.sha256(migrations).hexdigest(),
            'recipe_sha256_lf': hashlib.sha256(recipe.encode()).hexdigest(),
            'app_id': names.INSTALLER_APP_ID, 'program_directory': names.DISPLAY_NAME,
            'uninstall_registration': 'HKCU Software/Microsoft/Windows/CurrentVersion/Uninstall/{' + names.INSTALLER_APP_ID + '}_is1',
            'recipe_assertions': 'PASS', 'collector_enabled': False,
            'native_apply_enabled': False, 'installer_built': False,
            'installed_coexistence_proven': False, 'physical_cutover_proven': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', default=BASE)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = verify(args.base)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf8')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
