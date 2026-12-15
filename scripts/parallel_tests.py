"""Run each unittest file in its own process and report one combined result.

Standard library only, so a fresh virtual environment can run it. A file that
crashes, hangs or runs no tests counts as failed: a green result must mean that
every listed file really finished.

A project can make its tests fail on text read or written without a named
encoding; see EncodingGuard.
"""

import argparse
import functools
import importlib.util
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import warnings
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

RAN = re.compile(r'^Ran (\d+) tests? in ', re.MULTILINE)
SKIPPED = re.compile(r'skipped=(\d+)')
FILE_TIMEOUT_SECONDS = 15 * 60
SLOWEST_SHOWN = 5
# The first argument of a test process that runs one file with EncodingGuard.
GUARDED_FILE = '--guarded-file'


def default_jobs():
    # Half the cores: several agents may run tests on the same machine at once.
    return max(1, min(8, (os.cpu_count() or 2) // 2))


class Run:
    """The processes still running, so an interrupt can stop all of them."""

    def __init__(self):
        self.lock = threading.Lock()
        self.processes = set()
        self.stopping = False

    def start(self, command, **options):
        with self.lock:
            if self.stopping:
                return None
            process = subprocess.Popen(command, start_new_session=True, **options)
            self.processes.add(process)
            return process

    def finish(self, process):
        with self.lock:
            self.processes.discard(process)

    def stop(self):
        with self.lock:
            self.stopping = True
            running = list(self.processes)
        for process in running:
            kill_group(process)


def kill_group(process):
    try:
        if hasattr(os, 'killpg'):
            os.killpg(process.pid, signal.SIGKILL)
        else:
            # Windows has no process groups to signal; stop the test process itself.
            process.kill()
    except (ProcessLookupError, PermissionError):
        pass


def project_of(path):
    """The nearest folder above a test file that has a pyproject.toml.

    A file runs from its own project, so the tests of a project nested inside
    another repository import the same way as in a checkout of that project alone.
    """
    for folder in Path(path).resolve().parents:
        if (folder / 'pyproject.toml').is_file():
            return folder
    return Path.cwd()


@functools.cache
def own_code(project):
    """The folders whose code must name its text encoding, from pyproject.toml.

        [tool.parallel_tests]
        encoding_errors = ["src", "scripts", "tests"]

    Empty for a project without the setting; its tests run as before.
    """
    try:
        with (project / 'pyproject.toml').open('rb') as file:
            settings = tomllib.load(file)
    except FileNotFoundError:
        return ()
    folders = settings.get('tool', {}).get('parallel_tests', {}).get('encoding_errors', [])
    return tuple(project / folder for folder in folders)


def test_command(python, path, project):
    test = str(Path(path).resolve())
    folders = own_code(project)
    if not folders:
        return [python, '-m', 'unittest', test]
    # -X warn_default_encoding: Python warns at every text read or write
    # without an encoding (PEP 597), on every system, not only where the
    # default differs from UTF-8.
    return [python, '-X', 'warn_default_encoding', str(Path(__file__).resolve()), GUARDED_FILE,
            *(f'--own-code={folder}' for folder in folders), test]


def run_file(path, python, run, timeout):
    started = time.monotonic()
    project = project_of(path)
    with tempfile.TemporaryDirectory(
            prefix='fi-', ignore_cleanup_errors=os.name == 'nt') as temporary, tempfile.TemporaryFile() as output:
        environment = {**os.environ, 'TMPDIR': temporary}
        process = run.start(test_command(python, path, project), stdout=output,
                            stderr=subprocess.STDOUT, env=environment, cwd=project)
        if process is None:
            return result(path, started, 'stoppet', '')
        try:
            process.wait(timeout=timeout)
            status = None
        except subprocess.TimeoutExpired:
            status = f'stoppet etter {timeout} sekunder'
        # Children of a test may outlive it; none may survive into the next file.
        kill_group(process)
        process.wait()
        run.finish(process)
        output.seek(0)
        text = output.read().decode('utf8', 'replace')
    if status is None and process.returncode != 0:
        status = f'avsluttet med kode {process.returncode}'
    return result(path, started, status, text)


def result(path, started, status, text):
    ran = RAN.search(text)
    tests = int(ran.group(1)) if ran else 0
    summary = text[ran.end():] if ran else ''
    if status is None and not tests:
        status = 'kjørte ingen tester'
    return {
        'path': path,
        'seconds': time.monotonic() - started,
        'tests': tests,
        'skipped': sum(int(count) for count in SKIPPED.findall(summary)),
        'failure': status,
        'output': text,
    }


class EncodingGuard:
    """Make text read or written without a named encoding fail the test file.

    Without an encoding, Python uses the system's default: UTF-8 on macOS and
    Linux, but often cp1252 on Windows, where a Norwegian letter is then read
    wrong or cannot be written. With -X warn_default_encoding, Python warns at
    every such call on every system, so the mistake shows on Linux too.

    Only the project's own code counts: the folders from own_code, and the
    packages in them wherever they are imported from (an installed wheel, for
    instance). Python points each warning at the code that left out the
    encoding, also when it calls open() through pathlib or subprocess. A
    warning from other code is shown as before and fails nothing.

    The warning is raised as an error where the call is made. Code may catch
    that error and carry on, so every one is also noted, and the file fails at
    the end even when its tests passed.
    """

    def __init__(self, folders):
        self.folders = [Path(folder) for folder in folders]
        self.packages = top_level_packages(self.folders)
        roots = list(self.folders)
        for name, folder in self.packages.items():
            try:
                spec = importlib.util.find_spec(name)
            except (ImportError, ValueError):
                spec = None
            roots.extend(spec.submodule_search_locations if spec else [])
        self.roots = sorted({canonical(root) for root in roots})
        self.found = []
        self.show = None

    def owns(self, filename):
        path = canonical(filename)
        return any(path == root or path.startswith(root + os.sep) for root in self.roots)

    def install(self):
        # A filter that ignores the warning would hide it; make sure none does.
        warnings.filterwarnings('default', category=EncodingWarning)
        self.show = warnings.showwarning
        warnings.showwarning = self.showwarning

    def showwarning(self, message, category, filename, lineno, file=None, line=None):
        if not (issubclass(category, EncodingWarning) and self.owns(filename)):
            self.show(message, category, filename, lineno, file, line)
            return
        self.found.append(f'{filename}:{lineno}')
        message.add_note('Oppgi tegnsettet, for eksempel encoding="utf-8".')
        raise message

    def cover_children(self):
        """Also fail Python programs the tests start, as far as Python allows.

        A child gets the warnings through the environment, and an error for
        the project's packages and for its main program, which in these tests
        is the project's own script or code. PYTHONWARNINGS matches whole
        module names only, so every module is listed. A child is not covered
        when it runs with -I or -E or gets an environment of its own. Its
        error is not noted here, so a child that catches it passes.
        """
        os.environ['PYTHONWARNDEFAULTENCODING'] = '1'
        modules = ['__main__']
        for name, folder in self.packages.items():
            for path in sorted(folder.rglob('*.py')):
                parts = (name, *path.relative_to(folder).with_suffix('').parts)
                if parts[-1] == '__init__':
                    parts = parts[:-1]
                modules.append('.'.join(parts))
        options = [os.environ.get('PYTHONWARNINGS', '')]
        options += [f'error::EncodingWarning:{module}' for module in modules]
        os.environ['PYTHONWARNINGS'] = ','.join(option for option in options if option)

    def report(self):
        lines = [
            '',
            'Tekst ble lest eller skrevet uten oppgitt tegnsett i prosjektets egen kode.',
            'På Windows blir det ofte cp1252, ikke UTF-8. Oppgi tegnsettet, for eksempel',
            'encoding="utf-8", eller encoding="locale" der systemets tegnsett er riktig:',
        ]
        return '\n'.join(lines + [f'  {place}' for place in dict.fromkeys(self.found)])


def canonical(path):
    return os.path.normcase(os.path.realpath(path))


def top_level_packages(folders):
    """Each package directly importable from the folders, by name."""
    packages = {}
    for folder in folders:
        for marker in sorted(folder.rglob('__init__.py')):
            package = marker.parent
            if not (package.parent / '__init__.py').exists():
                packages.setdefault(package.name, package)
    return packages


def run_guarded_file(arguments):
    """Run one test file like python -m unittest does, with EncodingGuard."""
    import unittest

    parser = argparse.ArgumentParser(prog=GUARDED_FILE)
    parser.add_argument('--own-code', action='append', default=[])
    parser.add_argument('file')
    options = parser.parse_args(arguments)
    # python -m unittest puts the folder it starts from first on the path,
    # where Python has put the folder of this script. With -P it puts neither.
    if not sys.flags.safe_path:
        sys.path[0] = os.getcwd()
    guard = EncodingGuard(options.own_code)
    guard.install()
    guard.cover_children()
    sys.argv = [f'{Path(sys.executable).name} -m unittest', options.file]
    try:
        unittest.main(module=None)
        code = 0
    except SystemExit as stop:
        code = stop.code
    if guard.found:
        print(guard.report(), file=sys.stderr, flush=True)
        return 1
    return code


def interrupted(signum, frame):
    raise KeyboardInterrupt


def keep_awake(*, platform=sys.platform, start=subprocess.Popen):
    """Hold a Mac awake for as long as this runner lives.

    An idle Mac can sleep after a minute with nobody at it. The test
    processes then stand still until the caller's own time limit stops the
    run, which looks like a hang.
    """
    if platform != 'darwin':
        return None
    command = ['/usr/bin/caffeinate', '-is', '-w', str(os.getpid())]
    try:
        return start(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return None


def main(arguments=None):
    # A Windows console or pipe can use a code page without every character a
    # test prints; show those as escapes instead of stopping the whole run.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(errors='backslashreplace')
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('files', nargs='+', type=Path)
    parser.add_argument('--jobs', type=int, default=default_jobs())
    parser.add_argument('--timeout', type=int, default=FILE_TIMEOUT_SECONDS,
                        help='Sekunder per fil')
    parser.add_argument('--retry-failed', type=int, default=0,
                        help='Kjør feilede filer på nytt én og én opptil N ganger')
    parser.add_argument('--python', default=sys.executable)
    options = parser.parse_args(arguments)
    if options.jobs < 1:
        parser.error('--jobs må være minst 1')
    if options.retry_failed < 0:
        parser.error('--retry-failed må være minst 0')

    keep_awake()
    # Largest first: long files should not start last and stretch the run.
    files = sorted(options.files, key=lambda path: path.stat().st_size, reverse=True)
    started = time.monotonic()
    run = Run()
    results = []
    # Test processes have their own sessions, so a stopped runner must stop them itself.
    for name in ('SIGTERM', 'SIGHUP'):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), interrupted)
    pool = ThreadPoolExecutor(max_workers=options.jobs)
    completed = False
    try:
        futures = [pool.submit(run_file, path, options.python, run, options.timeout)
                   for path in files]
        for future in as_completed(futures):
            results.append(future.result())
            print('.' if results[-1]['failure'] is None else 'F', end='', flush=True)
        completed = True
    except KeyboardInterrupt:
        print('\nAvbrutt', file=sys.stderr)
        return 130
    finally:
        if not completed:
            # Windows has no SIGHUP.
            for name in ('SIGINT', 'SIGTERM', 'SIGHUP'):
                if hasattr(signal, name):
                    signal.signal(getattr(signal, name), signal.SIG_IGN)
            run.stop()
        pool.shutdown(wait=True, cancel_futures=True)
    print()

    flaky = []
    if options.retry_failed > 0:
        retry_indices = [index for index, item in enumerate(results) if item['failure']]
        if retry_indices:
            retry_completed = False
            try:
                for index in retry_indices:
                    original = results[index]
                    for attempt in range(1, options.retry_failed + 1):
                        print(f"Kjører {original['path'].name} på nytt ({attempt}/{options.retry_failed})...",
                              flush=True)
                        retried = run_file(original['path'], options.python, run, options.timeout)
                        if retried['failure'] is None:
                            print(f"\n===== FLAKY {original['path'].name} (første forsøk: "
                                  f"{original['failure']})\n{original['output']}")
                            results[index] = retried
                            flaky.append(original['path'].name)
                            break
                        results[index] = retried
                retry_completed = True
            except KeyboardInterrupt:
                print('\nAvbrutt', file=sys.stderr)
                return 130
            finally:
                if not retry_completed:
                    for name in ('SIGINT', 'SIGTERM', 'SIGHUP'):
                        if hasattr(signal, name):
                            signal.signal(getattr(signal, name), signal.SIG_IGN)
                    run.stop()

    failed = sorted((item for item in results if item['failure']),
                    key=lambda item: item['path'].name)
    for item in failed:
        print(f"\n===== {item['path'].name}: {item['failure']}\n{item['output']}")
    for item in sorted(results, key=lambda item: item['seconds'], reverse=True)[:SLOWEST_SHOWN]:
        print(f"{item['seconds']:7.1f}s  {item['path'].name}")
    tests = sum(item['tests'] for item in results)
    skipped = sum(item['skipped'] for item in results)
    print(f'{tests} tester i {len(results)} filer på {time.monotonic() - started:.1f} sekunder, '
          f'{skipped} hoppet over, {options.jobs} samtidige')
    if flaky:
        print('FLAKY: ' + ', '.join(sorted(flaky)))
    if failed:
        print('FEILET: ' + ', '.join(item['path'].name for item in failed))
        return 1
    print('OK')
    return 0


if __name__ == '__main__':
    if sys.argv[1:2] == [GUARDED_FILE]:
        sys.exit(run_guarded_file(sys.argv[2:]))
    sys.exit(main())
