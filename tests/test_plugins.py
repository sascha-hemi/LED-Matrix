from __future__ import annotations

import base64
import hashlib
import json
import time
import zipfile
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from conftest import make_config
from pixelwand.config.models import PluginSource
from pixelwand.engine.state import StateCache
from pixelwand.plugins import ManifestError, PluginManager, load_manifest
from pixelwand.plugins.installer import Installer, InstallError, pack, sha256_file
from pixelwand.plugins.scaffold import create_plugin
from pixelwand.plugins.signing import SignatureError, verify_minisign
from pixelwand.plugins.store import Store
from pixelwand_sdk import Canvas


def scaffold(tmp_path: Path, plugin_id: str = "de.test.demo") -> Path:
    directory = tmp_path / "src-plugin"
    create_plugin(directory, plugin_id, "Demo")
    return directory


def test_scaffold_produces_valid_manifest(tmp_path: Path):
    manifest = load_manifest(scaffold(tmp_path))
    assert manifest.id == "de.test.demo" and manifest.has_code and manifest.api_compatible
    assert manifest.component_name(manifest.components[0], bundled=False) == "de.test.demo/example"


def test_manifest_rejects_escaping_paths_and_bad_api(tmp_path: Path):
    (tmp_path / "plugin.toml").write_text(
        '[plugin]\nid="a.b"\nname="x"\nversion="1.0"\n[[components]]\ntype="content"\npath="../../etc"\n'
    )
    with pytest.raises(ManifestError, match="relativ"):
        load_manifest(tmp_path)
    (tmp_path / "plugin.toml").write_text('[plugin]\nid="a.b"\nname="x"\nversion="1.0"\napi=">=9"\n')
    assert not load_manifest(tmp_path).api_compatible


def test_install_update_rollback_remove(tmp_path: Path):
    source = scaffold(tmp_path)
    installer = Installer(tmp_path / "var")
    installer.install_package(pack(source, tmp_path / "dist"))
    assert installer.current_dir("de.test.demo").name == "0.1.0"
    manifest = source / "plugin.toml"
    manifest.write_text(manifest.read_text().replace('"0.1.0"', '"0.2.0"'))
    package = pack(source, tmp_path / "dist")
    installer.install_package(package, sha256_file(package))
    assert installer.current_dir("de.test.demo").name == "0.2.0"
    assert installer.rollback("de.test.demo").plugin.version == "0.1.0"
    installer.remove("de.test.demo")
    assert installer.installed() == {}


def test_installer_rejects_wrong_hash_and_zip_slip(tmp_path: Path):
    installer = Installer(tmp_path / "var")
    package = pack(scaffold(tmp_path), tmp_path / "dist")
    with pytest.raises(InstallError, match="SHA-256"):
        installer.install_package(package, "0" * 64)
    evil = tmp_path / "evil.mxp"
    with zipfile.ZipFile(evil, "w") as archive:
        archive.writestr("../outside.txt", "x")
    with pytest.raises(InstallError, match="Unsicherer Pfad"):
        installer.install_package(evil)
    assert not (tmp_path / "outside.txt").exists()


def minisign(data: bytes, prehashed: bool = True) -> tuple[str, str]:
    key = Ed25519PrivateKey.generate()
    key_id = b"\x01\x02\x03\x04\x05\x06\x07\x08"
    public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    message = hashlib.blake2b(data, digest_size=64).digest() if prehashed else data
    signature = key.sign(message)
    comment = "timestamp:1 file:index.json"
    global_signature = key.sign(signature + comment.encode())
    text = "\n".join(
        [
            "untrusted comment: test",
            base64.b64encode((b"ED" if prehashed else b"Ed") + key_id + signature).decode(),
            f"trusted comment: {comment}",
            base64.b64encode(global_signature).decode(),
        ]
    )
    return text, base64.b64encode(b"Ed" + key_id + public).decode()


@pytest.mark.parametrize("prehashed", [True, False])
def test_minisign_accepts_valid_and_rejects_tampered(prehashed: bool):
    data = b'{"plugins": []}'
    signature, public = minisign(data, prehashed)
    assert verify_minisign(data, signature, public) == "timestamp:1 file:index.json"
    with pytest.raises(SignatureError):
        verify_minisign(data + b" ", signature, public)
    _, other_key = minisign(data, prehashed)
    with pytest.raises(SignatureError):
        verify_minisign(data, signature, other_key.replace(other_key[4:8], "AAAA"))


async def test_store_lists_local_source_and_refuses_unsigned_remote(tmp_path: Path):
    plugins_dir = tmp_path / "source"
    create_plugin(plugins_dir / "demo", "de.test.demo", "Demo")
    store = Store(
        [
            PluginSource(name="lokal", path=plugins_dir),
            PluginSource(name="fern", url="https://example.invalid/index.json"),
        ],
        tmp_path / "cache",
    )
    await store.refresh()
    assert [e.id for e in store.search("demo")] == ["de.test.demo"]
    assert "Signaturschlüssel" in store.errors["fern"]
    package, _ = await store.fetch_package(store.find("de.test.demo"))
    assert Installer(tmp_path / "var").install_package(package).id == "de.test.demo"


def test_local_index_file(tmp_path: Path):
    index = {
        "plugins": [
            {
                "id": "a.b",
                "name": "AB",
                "versions": [
                    {"version": "1.0", "url": "https://x/a.mxp", "sha256": "ab"},
                    {"version": "1.2"},
                ],
            }
        ]
    }
    (tmp_path / "index.json").write_text(json.dumps(index))
    from pixelwand.plugins.store import _entries_from_index

    entries = _entries_from_index(index, "test")
    assert entries[0].latest.version == "1.2"


def test_isolated_plugin_renders_in_own_process_and_recovers(tmp_path: Path):
    config = make_config(tmp_path)
    cache = StateCache()
    manager = PluginManager(config.plugins, config.assets_dir, cache)
    manager.installer.install_dir(scaffold(tmp_path))
    manager.discover()
    try:
        assert manager.describe()[-1]["isolated"]
        scene = manager.create("scene", "de.test.demo/example", {"speed": 1.0}, (32, 32))
        canvas = Canvas.new(32, 32)
        scene.on_show()
        scene.render(canvas, 0.5, 0.016)
        assert scene.error is None and canvas.pixels.any()
        process = scene._process
        assert process is not None and process.pid != 0
        # Absturz des Plugin-Prozesses darf den Kern nicht mitreißen
        process.kill()
        process.wait()
        scene.render(canvas, 0.6, 0.016)
        scene.render(canvas, 0.7, 0.016)
        assert scene.done()
        scene._retry_at = time.monotonic() - 1
        scene.render(canvas, 0.8, 0.016)  # Neustart
        scene.render(canvas, 0.9, 0.016)
        assert scene.error is None and scene._process is not None
    finally:
        manager.shutdown()


def test_isolated_plugin_reports_bad_options(tmp_path: Path):
    config = make_config(tmp_path)
    manager = PluginManager(config.plugins, config.assets_dir, StateCache())
    manager.installer.install_dir(scaffold(tmp_path))
    manager.discover()
    try:
        scene = manager.create("scene", "de.test.demo/example", {"speed": "x"}, (32, 32))
        assert scene.error and "speed" in scene.error
    finally:
        manager.shutdown()


def test_disable_plugin_removes_components(tmp_path: Path):
    config = make_config(tmp_path)
    manager = PluginManager(config.plugins, config.assets_dir, StateCache())
    manager.installer.install_dir(scaffold(tmp_path))
    manager.discover()
    assert "de.test.demo/example" in manager.component_names("scene")
    manager.set_enabled("de.test.demo", False)
    assert "de.test.demo/example" not in manager.component_names("scene")
    manager.shutdown()


def test_own_signatures_roundtrip_and_reject_wrong_key():
    from pixelwand.plugins.signing import generate_key, public_key, sign_minisign

    secret, public = generate_key()
    assert public_key(secret) == public
    data = b'{"plugins": []}'
    signature = sign_minisign(data, secret, "file:index.json")
    assert verify_minisign(data, signature, public) == "file:index.json"
    with pytest.raises(SignatureError):
        verify_minisign(data + b"x", signature, public)
    _, other = generate_key()
    with pytest.raises(SignatureError):
        verify_minisign(data, signature, other)
    with pytest.raises(SignatureError):
        sign_minisign(data, "kein-schluessel")
