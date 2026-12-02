"""Publish a validated offline build as a directory, preserving the preceding build on failure."""
import os
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def _build_lock(path):
    # OS releases this lock if the process stops. Keep the same inode for competing writers.
    with path.open('a+b') as lock:
        lock.seek(0, os.SEEK_END)
        if lock.tell() == 0:
            lock.write(b'0')
            lock.flush()
        lock.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def publish(out, generate):
    out = Path(out).absolute()
    out.parent.mkdir(parents=True, exist_ok=True)
    backup = out.parent / ('.' + out.name + '.vta-previous')
    with _build_lock(out.parent / ('.' + out.name + '.vta-lock')):
        if backup.exists() and not out.exists():
            backup.rename(out)
        with tempfile.TemporaryDirectory(prefix='vta-stage-', dir=out.parent) as stage:
            new = Path(stage) / 'handoff'
            report = generate(new)
            if out.is_symlink() or backup.is_symlink():
                raise ValueError('Choose an ordinary output directory')
            if out.exists():
                expected = {p.relative_to(new) for p in new.rglob('*')}
                if any(p.is_symlink() or p.relative_to(out) not in expected for p in out.rglob('*')):
                    raise ValueError('Output contains unrelated files; choose another directory')
                if any(out.iterdir()) and not (out / 'manifest.json').is_file():
                    raise ValueError('Output directory is not a previous handoff')
            if backup.exists():
                # Only our known directory layout may be removed after an interrupted cleanup.
                expected = {p.relative_to(new) for p in new.rglob('*')}
                if any(p.is_symlink() or p.relative_to(backup) not in expected for p in backup.rglob('*')):
                    raise ValueError('Prior handoff backup contains unrelated files')
                shutil.rmtree(backup)
            if out.exists():
                out.rename(backup)
            try:
                new.rename(out)
            except BaseException:
                if backup.exists():
                    backup.rename(out)
                raise
            if backup.exists():
                shutil.rmtree(backup)
            return report
