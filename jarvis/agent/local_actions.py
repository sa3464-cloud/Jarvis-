"""Run explicit, locally configured app, script, and file commands."""

import json
import ntpath
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import subprocess
import sys

from . import voice
from .app_windows import AppWindows


APPS = {
    'calculator': 'System32/calc.exe',
    'notepad': 'System32/notepad.exe',
    'paint': 'System32/mspaint.exe',
    'file explorer': 'explorer.exe',
}
APP_ALIASES = {'chrome': 'google chrome', 'edge': 'microsoft edge', 'vs code': 'visual studio code'}
PROTECTED = {'.git', '.agents', '.codex', '.aws', '.secrets', '.ssh'}
MAX_LIST = 50
MAX_READ = 8192
SCRIPT_TIMEOUT = 30
IS_RESERVED = getattr(ntpath, 'isreserved', lambda name: PureWindowsPath(name).is_reserved())


def _absolute_local(value, setting):
    path = Path(value).expanduser()
    if (not path.is_absolute() or '..' in path.parts or
            (os.name == 'nt' and not re.fullmatch(r'[a-zA-Z]:', path.drive))):
        raise ValueError(f'{setting} must use an absolute path on this computer.')
    return path


def _windows_directory():
    if os.name != 'nt':
        raise RuntimeError('These app shortcuts require Windows.')
    return _absolute_local(os.environ.get('SystemRoot', 'C:/Windows'), 'SystemRoot')


def _start_apps(windows):
    powershell = windows / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    script = ('[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding; '
              'Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress')
    try:
        result = subprocess.run([str(powershell), '-NoProfile', '-NonInteractive', '-Command', script],
                                stdin=subprocess.DEVNULL, capture_output=True, encoding='utf-8',
                                errors='replace', timeout=8, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
        rows = json.loads(result.stdout) if result.stdout.strip() else []
    except (OSError, subprocess.SubprocessError, ValueError):
        raise RuntimeError('Jarvis could not read the Windows Start menu apps.') from None
    apps = {}
    for row in rows if isinstance(rows, list) else [rows]:
        if not isinstance(row, dict):
            continue
        name, app_id = row.get('Name'), row.get('AppID')
        if not isinstance(name, str) or not name or not isinstance(app_id, str) or not app_id or re.search(r'["\x00-\x1f,]', app_id):
            continue
        key = name.casefold()
        if key in apps and apps[key][1] != app_id:
            apps[key] = (name, None)
        else:
            apps[key] = (name, app_id)
    return apps


def _open_app(args):
    requested = ' '.join(args).strip()
    name = requested.casefold()
    windows = _windows_directory()
    if name in ('', 'list'):
        labels = sorted({*APPS, *(app[0] for app in _start_apps(windows).values())}, key=str.casefold)
        listed = '\n'.join(labels[:50])
        suffix = '\nMore installed apps can be opened by their exact Start menu name.' if len(labels) > 50 else ''
        return 'Windows apps\n' + listed + suffix
    app_id = executable = None
    if name in APPS and (windows / APPS[name]).is_file():
        label, command = requested, [str(windows / APPS[name])]
        executable = command[0]
    else:
        apps = _start_apps(windows)
        match = apps.get(name) or apps.get(APP_ALIASES.get(name))
        if not match:
            raise ValueError('App not found. Use /app list or give the exact Windows Start menu name.')
        label, app_id = match
        if not app_id:
            raise ValueError('More than one Start menu app has that name. Use its full name.')
        command = [str(windows / 'explorer.exe'), 'shell:AppsFolder\\' + app_id]
    desktop = AppWindows()
    window = desktop.find(label, app_id, executable)
    if not window:
        try:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL)
        except OSError as error:
            raise RuntimeError(f'Windows could not launch {label}.') from error
        window = desktop.wait(label, app_id, executable, process.pid if executable else None)
        if not window:
            return f'I asked Windows to open {label}. Its window has not appeared yet.'
    result = desktop.present(window)
    if result == 'foreground':
        return f'{label} is in front.'
    if result == 'visible':
        return f'{label} is open. Windows kept another window in front.'
    return f'I found {label} and asked Windows to restore its window.'


def _run_script(args):
    try:
        scripts = json.loads(voice.settings().get('JARVIS_SCRIPTS') or '{}')
        if not isinstance(scripts, dict) or any(
            not re.fullmatch(r'[a-zA-Z0-9_-]{1,48}', name) or not isinstance(path, str)
            for name, path in scripts.items()
        ):
            raise ValueError
    except ValueError:
        raise ValueError('Set JARVIS_SCRIPTS to a JSON object mapping script names to paths.') from None
    if not args or args == ['list']:
        return 'Registered scripts: ' + ', '.join(sorted(scripts)) + '.' if scripts else 'No scripts are registered.'
    if len(args) != 1 or args[0] not in scripts:
        raise ValueError('Choose one registered script from /script list.')
    name = args[0]
    path = _absolute_local(scripts[name], f'Script {name}')
    if not path.is_file() or _is_link(path.lstat()):
        raise RuntimeError('The registered script must be a local, regular file.')
    suffix = path.suffix.casefold()
    if suffix == '.py':
        command = [sys.executable, str(path)]
    elif suffix == '.ps1' and os.name == 'nt':
        windows = _absolute_local(os.environ.get('SystemRoot', 'C:/Windows'), 'SystemRoot')
        powershell = windows / 'System32/WindowsPowerShell/v1.0/powershell.exe'
        command = [str(powershell), '-NoProfile', '-NonInteractive', '-File', str(path)]
    else:
        raise ValueError('Register a Python .py script or a Windows PowerShell .ps1 script.')
    try:
        result = subprocess.run(command, cwd=path.parent, timeout=SCRIPT_TIMEOUT,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f'Script {name} timed out after {SCRIPT_TIMEOUT} seconds.') from None
    except OSError:
        raise RuntimeError(f'Could not start script {name}.') from None
    if result.returncode:
        raise RuntimeError(f'Script {name} exited with code {result.returncode}.')
    return f'Script {name} completed.'


def _is_link(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _protected(part):
    name = part.casefold()
    return name in PROTECTED or name == '.env' or name.startswith('.env.')


def _file_root():
    setting = voice.settings().get('JARVIS_FILE_ROOT', '').strip()
    if not setting:
        raise RuntimeError('Set JARVIS_FILE_ROOT to the folder Jarvis can manage.')
    root = _absolute_local(setting, 'JARVIS_FILE_ROOT')
    if any(_protected(part) for part in root.parts):
        raise ValueError('Choose a separate folder for Jarvis file commands.')
    try:
        for directory in (*reversed(root.parents), root):
            info = directory.lstat()
            if _is_link(info) or not stat.S_ISDIR(info.st_mode):
                raise ValueError('The file workspace must be a local folder without links.')
    except FileNotFoundError:
        raise RuntimeError('Create the JARVIS_FILE_ROOT folder before using file commands.') from None
    return root.resolve(strict=True)


def _check_part(part):
    if (part == '..' or _protected(part) or part.endswith((' ', '.')) or
            any(char in '\\/:*?"<>|' or ord(char) < 32 for char in part) or
            IS_RESERVED(part)):
        raise ValueError('Use a normal relative path inside the file workspace.')


def _file_path(root, name, *, allow_root=False, create=False):
    relative = Path(name)
    if relative.anchor or (not relative.parts and not allow_root):
        raise ValueError('Use a relative path inside the file workspace.')
    current = root
    for index, part in enumerate(relative.parts):
        _check_part(part)
        current /= part
        last = index == len(relative.parts) - 1
        try:
            info = current.lstat()
        except FileNotFoundError:
            if last and create:
                break
            raise ValueError('The requested path or its parent does not exist.') from None
        if _is_link(info) or (not last and not stat.S_ISDIR(info.st_mode)):
            raise ValueError('Links and non-directory parents cannot be used in the file workspace.')
        if last and create:
            raise ValueError('The destination already exists.')
    resolved = current.resolve(strict=not create)
    try:
        for part in resolved.relative_to(root).parts:
            _check_part(part)
    except ValueError:
        raise ValueError('Use a normal relative path inside the file workspace.') from None
    return resolved


def _list_files(directory):
    if not directory.is_dir():
        raise ValueError('Choose a folder to list.')
    entries = []
    with os.scandir(directory) as listing:
        for entry in listing:
            try:
                _check_part(entry.name)
                info = entry.stat(follow_symlinks=False)
            except (ValueError, FileNotFoundError):
                continue
            if _is_link(info):
                continue
            if len(entries) >= MAX_LIST:
                entries.append('More entries are available in this folder.')
                break
            entries.append(entry.name + ('/' if stat.S_ISDIR(info.st_mode) else ''))
    return '\n'.join(entries) or 'The folder is empty.'


def _read_file(path):
    if not path.is_file():
        raise ValueError('Choose a text file to read.')
    with path.open('rb') as stream:
        raw = stream.read(MAX_READ + 1)
    if len(raw) > MAX_READ:
        raise ValueError(f'Choose a text file no larger than {MAX_READ} bytes.')
    try:
        if b'\0' in raw:
            raise ValueError
        return raw.decode('utf-8-sig') or 'The file is empty.'
    except ValueError:
        raise ValueError('Choose a UTF-8 text file.') from None


def _files(args):
    if not args:
        return 'File commands: /files list [path], /files read path, /files mkdir path, /files move source destination.'
    operation, *paths = args
    valid_counts = {'list': (0, 1), 'read': (1,), 'mkdir': (1,), 'move': (2,)}
    if operation not in valid_counts or len(paths) not in valid_counts[operation]:
        raise ValueError('Use /files to see file commands and path arguments.')
    try:
        root = _file_root()
        if operation == 'list':
            return _list_files(_file_path(root, paths[0] if paths else '.', allow_root=True))
        if operation == 'read':
            return _read_file(_file_path(root, paths[0]))
        if operation == 'mkdir':
            _file_path(root, paths[0], create=True).mkdir()
            return f'Created folder {paths[0]}.'
        if os.name != 'nt':
            raise RuntimeError('Moving files with these commands requires Windows.')
        source = _file_path(root, paths[0])
        target = _file_path(root, paths[1], create=True)
        source.rename(target)
        return f'Moved {paths[0]} to {paths[1]}.'
    except FileExistsError:
        raise ValueError('The destination already exists.') from None
    except OSError:
        raise RuntimeError('Windows could not complete the file operation.') from None


def run(action, args):
    """Execute a local command with arguments obtained from an explicit user request."""
    handlers = {'app': _open_app, 'script': _run_script, 'files': _files}
    return handlers[action](list(args))
