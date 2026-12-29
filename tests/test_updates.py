"""Test companion extraction and change detection without requiring a container engine."""

import io
import json
import tarfile
from unittest.mock import Mock

import pytest

from deploy.sync_companion import DOMAIN, SERVICE, install, sources


def archive(extra=()):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for name, data in [
            ("manifest.json", json.dumps({"domain": DOMAIN}).encode()),
            ("__init__.py", b""),
            ("discovery.py", b"# initial"),
            *extra,
        ]:
            member = tarfile.TarInfo(name)
            member.size = len(data)
            tar.addfile(member, io.BytesIO(data))
    return buffer.getvalue()


def test_only_provider_files():
    with pytest.raises(ValueError, match="Unexpected"):
        sources(archive([("../file.py", b"")]))


def test_install_restart_and_recover(tmp_path):
    reload_provider = Mock()
    files = sources(archive())
    assert install(tmp_path, files, reload_provider)
    assert not install(tmp_path, files, reload_provider)
    reload_provider.assert_called_once()
    update = files | {"discovery.py": b"# changed"}
    restart = Mock(side_effect=[RuntimeError("failed health check"), None])
    with pytest.raises(RuntimeError, match="failed health"):
        install(tmp_path, update, restart)
    assert restart.call_count == 2
    installed = tmp_path / SERVICE / "discovery.py"
    assert installed.read_bytes() == files["discovery.py"]
    with pytest.raises(RuntimeError, match="previously failed"):
        install(tmp_path, update, restart)
    assert install(tmp_path, update, reload_provider, force=True)
    assert installed.read_bytes() == update["discovery.py"]


def test_source_files_can_be_added_and_removed(tmp_path):
    initial = sources(archive())
    expanded = sources(archive([("controls.py", b"# controls")]))
    install(tmp_path, initial, Mock())
    assert install(tmp_path, expanded, Mock())
    assert (tmp_path / SERVICE / "controls.py").exists()
    assert install(tmp_path, initial, Mock())
    assert not (tmp_path / SERVICE / "controls.py").exists()


def test_preserve_old_mount_and_reject_ambiguous_layout(tmp_path):
    root = tmp_path / SERVICE
    nested = root / DOMAIN
    nested.mkdir(parents=True)
    files = sources(archive())
    assert install(tmp_path, files, Mock())
    assert (nested / "manifest.json").is_file()
    assert not (root / "manifest.json").exists()
    (root / "manifest.json").write_bytes(files["manifest.json"])
    with pytest.raises(ValueError, match="Both flat and nested"):
        install(tmp_path, files, Mock())


def test_flat_mount_noop(tmp_path):
    target = tmp_path / SERVICE
    target.mkdir()
    files = sources(archive())
    for name, content in files.items():
        (target / name).write_bytes(content)
    restart = Mock()
    assert not install(tmp_path, files, restart)
    restart.assert_not_called()
    assert not (target / DOMAIN).exists()
