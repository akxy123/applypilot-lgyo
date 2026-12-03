"""Tests for Chrome profile setup and Preferences patching.

Regression test for: extensions.settings being wiped by _suppress_restore_nag(),
which caused manually-installed extensions (ApplyPilot) to disappear on every
Chrome restart.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))


class TestSuppressRestoreNag(unittest.TestCase):
    """_suppress_restore_nag() must patch preferences without destroying extension state."""

    def setUp(self):
        # The extension key is persisted under config.APP_DIR; point it at a
        # temp dir so tests never write into the real ~/.applypilot.
        from unittest.mock import patch

        from applypilot import config
        app_dir = Path(tempfile.mkdtemp())
        patcher = patch.object(config, "APP_DIR", app_dir)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _make_prefs(self, extra: dict | None = None) -> tuple[Path, Path]:
        """Write a minimal Preferences file to a temp dir. Returns (profile_dir, prefs_file)."""
        tmp = tempfile.mkdtemp()
        profile_dir = Path(tmp)
        default_dir = profile_dir / "Default"
        default_dir.mkdir()
        prefs = {
            "profile": {"exit_type": "Crashed"},
            "session": {"restore_on_startup": 1},
        }
        if extra:
            prefs.update(extra)
        prefs_file = default_dir / "Preferences"
        prefs_file.write_text(json.dumps(prefs), encoding="utf-8")
        return profile_dir, prefs_file

    def _read_prefs(self, prefs_file: Path) -> dict:
        return json.loads(prefs_file.read_text(encoding="utf-8"))

    def test_removes_in_profile_extension_entries(self):
        """Extension registration and cleanup:
        - Injects our extension (stable ID from manifest key) with correct worker path
        - Pins our extension (adds to pinned_extensions)
        - Removes stale entries: web-store, in-profile, source-dir, old path-computed IDs
        - Keeps Chrome built-ins (/opt/google/chrome/)
        """
        import tempfile
        from unittest.mock import patch

        # The actual ID Chrome assigns is computed from the manifest's `key`
        # field, which is set to the per-install random key (decision #38).
        # _applypilot_ext_id() resolves this at runtime.
        from applypilot.apply.chrome import _applypilot_ext_id
        APPLYPILOT_EXT_ID = _applypilot_ext_id()
        OLD_SRC_EXT_ID = "eloakdpcfbnnadhnohionnmicpmedapk"

        tmp = Path(tempfile.mkdtemp())
        profile_dir = tmp
        default_dir = profile_dir / "Default"
        default_dir.mkdir()
        fake_worker_dir = tmp / "chrome-workers"
        expected_worker_path = str(fake_worker_dir / "extensions" / "worker-0")

        OLD_WRONG_KEY_ID = "lafmhibgcablhganbgeffcppmpfjlmpn"
        prefs = {
            "profile": {"exit_type": "Normal"},
            "session": {"restore_on_startup": 1},
            "extensions": {
                "pinned_extensions": [OLD_SRC_EXT_ID, "momentumextensionid00000000000"],
                "settings": {
                    "momentumextensionid00000000000": {
                        "path": str(default_dir / "Extensions" / "momentumid"),
                    },
                    OLD_SRC_EXT_ID: {
                        "path": "/home/user/Code/ApplyPilot/src/applypilot/apply/extension",
                    },
                    "chromebuiltinextensionid000000": {
                        "path": "/opt/google/chrome/resources/pdf",
                    },
                    # Old wrong key-derived ID pointing to worker ext dir (same as correct ID).
                    # The keep_prefix check would have spared this, so it needs explicit deletion.
                    OLD_WRONG_KEY_ID: {
                        "path": expected_worker_path,
                    },
                },
            },
        }
        prefs_file = default_dir / "Preferences"
        prefs_file.write_text(json.dumps(prefs), encoding="utf-8")

        from applypilot.apply.chrome import _suppress_restore_nag
        with patch("applypilot.config.CHROME_WORKER_DIR", fake_worker_dir):
            _suppress_restore_nag(profile_dir, worker_id=0)

        result = self._read_prefs(prefs_file)
        settings = result.get("extensions", {}).get("settings", {})
        pinned = result.get("extensions", {}).get("pinned_extensions", [])

        # Stale entries removed
        self.assertNotIn("momentumextensionid00000000000", settings,
                         "In-profile web-store extension should be removed")
        self.assertNotIn(OLD_SRC_EXT_ID, settings,
                         "Old source-dir extension entry should be removed")
        # Old wrong key-derived ID must be removed unconditionally from settings,
        # even when its path starts with the worker ext prefix (keep_prefix check
        # would have spared it, causing Chrome to refuse the correct ID — same dir).
        self.assertNotIn("lafmhibgcablhganbgeffcppmpfjlmpn", settings,
                         "Old wrong key-derived ID must be deleted from settings")

        # Chrome built-in preserved
        self.assertIn("chromebuiltinextensionid000000", settings,
                      "Chrome built-in should be preserved")

        # Our extension injected with correct path and enabled
        self.assertIn(APPLYPILOT_EXT_ID, settings,
                      "ApplyPilot extension entry should be injected")
        self.assertEqual(settings[APPLYPILOT_EXT_ID]["path"], expected_worker_path,
                         "Extension path should point to worker-specific dir")
        self.assertEqual(settings[APPLYPILOT_EXT_ID]["disable_reasons"], 0,
                         "Extension should have no disable reasons")
        # active_permissions must be present so Chrome doesn't treat the extension as
        # "not yet installed" (which causes ERR_BLOCKED_BY_CLIENT on popup.html)
        self.assertIn("active_permissions", settings[APPLYPILOT_EXT_ID],
                      "active_permissions must be injected to allow Chrome to load extension")
        self.assertEqual(
            sorted(settings[APPLYPILOT_EXT_ID]["active_permissions"]["api"]),
            sorted(["activeTab", "alarms", "storage"]),
        )

        # Our extension pinned, old ID removed from pinned list
        self.assertIn(APPLYPILOT_EXT_ID, pinned,
                      "ApplyPilot extension should be in pinned_extensions")
        self.assertNotIn(OLD_SRC_EXT_ID, pinned,
                         "Old source-dir extension ID should be removed from pinned list")
        self.assertNotIn("momentumextensionid00000000000", pinned,
                         "Web-store extensions should be removed from pinned list")

    def test_enables_developer_mode(self):
        """Developer mode is set to True so --load-extension works."""
        profile_dir, prefs_file = self._make_prefs()
        from applypilot.apply.chrome import _suppress_restore_nag
        _suppress_restore_nag(profile_dir)
        result = self._read_prefs(prefs_file)
        self.assertTrue(result["extensions"]["ui"]["developer_mode"])

    def test_sets_new_tab_on_startup_without_worker_id(self):
        """Without worker_id, restore_on_startup=5 (New Tab page)."""
        profile_dir, prefs_file = self._make_prefs()
        from applypilot.apply.chrome import _suppress_restore_nag
        _suppress_restore_nag(profile_dir)
        result = self._read_prefs(prefs_file)
        self.assertEqual(result["session"]["restore_on_startup"], 5)
        self.assertNotIn("startup_urls", result["session"])

    def test_sets_startup_url_with_worker_id(self):
        """With worker_id=2, restore_on_startup=4 and startup_urls points to the worker server."""
        profile_dir, prefs_file = self._make_prefs()
        from applypilot.apply.chrome import _suppress_restore_nag
        _suppress_restore_nag(profile_dir, worker_id=2)
        result = self._read_prefs(prefs_file)
        self.assertEqual(result["session"]["restore_on_startup"], 4,
                         "Expected 4 (specific URLs) when worker_id is provided")
        self.assertEqual(result["session"]["startup_urls"], ["http://localhost:7382/"],
                         "startup_urls should point to port 7380+worker_id")

    def test_suppresses_crash_restore(self):
        """exit_type is reset to Normal to prevent the restore-session nag."""
        profile_dir, prefs_file = self._make_prefs()
        from applypilot.apply.chrome import _suppress_restore_nag
        _suppress_restore_nag(profile_dir)
        result = self._read_prefs(prefs_file)
        self.assertEqual(result["profile"]["exit_type"], "Normal")

    def test_disables_sync(self):
        """Google sync is disabled to prevent extension contamination."""
        profile_dir, prefs_file = self._make_prefs()
        from applypilot.apply.chrome import _suppress_restore_nag
        _suppress_restore_nag(profile_dir)
        result = self._read_prefs(prefs_file)
        self.assertFalse(result["sync"]["requested"])
        self.assertFalse(result["signin"]["allowed"])

    def test_no_op_when_prefs_missing(self):
        """No exception when Preferences file doesn't exist yet."""
        import tempfile
        tmp = Path(tempfile.mkdtemp())
        from applypilot.apply.chrome import _suppress_restore_nag
        _suppress_restore_nag(tmp)  # should not raise


class TestExtensionKey(unittest.TestCase):
    """Extension key generation and ID derivation run in-process, no openssl."""

    # A throwaway RSA-2048 public key (SubjectPublicKeyInfo DER, base64).
    # Expected ID computed with openssl, independently of our code:
    #   openssl pkey -in k.pem -pubout -outform DER -out pub.der
    #   openssl dgst -sha256 -r pub.der | cut -c1-32 | tr '0-9a-f' 'a-p'
    KNOWN_PUBKEY_B64 = (
        "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEA4mWCuICaffURfNffC22YU/e74zO6"
        "dD0uOF5/G7ju6GgxIVam90lbodmBDT/oEgmJM0cP9fL3YRL9faNOFZdWEwu7JhtkmbjdzaKi"
        "oD8mcsVTEFT3uSXOt+LjY0g20GB7iGV4zujcXjRZMAOF7xZFHuuKMJOi6LrA/waDuDDQI6Qs"
        "zGy4Wy7IVQRQ6+Dg63KiEQJljncZdRup8Xj0NY/kdEPKytZtjaAHHET0M9h0afhJB7+qL5Gt"
        "cHXyu1cFxcLVViOR/q/TVuAvMx+1QaHrleSOMoaaqXnZ4ipH52TjDKpc54n/zOPBaZgl/a6/"
        "5wKoZlm7Q9l0pqUM6xgGP9GWkQIDAQAB"
    )
    KNOWN_EXT_ID = "hhdnefgomdakmbjcfbejldfhclikkjdh"

    def setUp(self):
        from unittest.mock import patch

        from applypilot import config
        self.app_dir = Path(tempfile.mkdtemp())
        patcher = patch.object(config, "APP_DIR", self.app_dir)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_known_key_matches_openssl_id(self):
        from applypilot.apply.chrome import _compute_extension_id
        self.assertEqual(_compute_extension_id(self.KNOWN_PUBKEY_B64), self.KNOWN_EXT_ID)

    def test_generated_key_is_rsa2048_spki_without_subprocess(self):
        import base64
        import subprocess
        from unittest.mock import patch

        from cryptography.hazmat.primitives.serialization import load_der_public_key

        from applypilot.apply.chrome import _compute_extension_id, _get_or_create_extension_key

        with patch.object(subprocess, "check_output", side_effect=AssertionError("openssl called")), \
             patch.object(subprocess, "run", side_effect=AssertionError("openssl called")):
            b64 = _get_or_create_extension_key()

        pub = load_der_public_key(base64.b64decode(b64))  # raises if not valid SPKI DER
        self.assertEqual(pub.key_size, 2048)
        ext_id = _compute_extension_id(b64)
        self.assertRegex(ext_id, r"^[a-p]{32}$")

    def test_key_persisted_and_reused(self):
        from applypilot.apply.chrome import _get_or_create_extension_key
        first = _get_or_create_extension_key()
        self.assertEqual((self.app_dir / "extension_key.b64").read_text(encoding="utf-8"), first)
        self.assertEqual(_get_or_create_extension_key(), first)


class TestSetupWorkerProfileExtensionWipe(unittest.TestCase):
    """setup_worker_profile() wipes the entire in-profile Extensions directory.

    Our extension loads via --load-extension (outside user-data-dir), so nothing
    in Default/Extensions/ is needed.  All extensions are wiped to prevent
    Chrome from re-downloading legacy extensions (Momentum, Tampermonkey, etc.).
    """

    def _plant_extension(self, profile_dir: Path, ext_id: str,
                         version: str, name: str) -> Path:
        """Create a fake extension at Default/Extensions/{ext_id}/{version}_0/."""
        ext_ver_dir = profile_dir / "Default" / "Extensions" / ext_id / f"{version}_0"
        ext_ver_dir.mkdir(parents=True)
        manifest = {"name": name, "version": version, "manifest_version": 3}
        (ext_ver_dir / "manifest.json").write_text(json.dumps(manifest))
        return ext_ver_dir

    def test_wipes_all_extension_files(self):
        """ALL extensions (including ApplyPilot) are removed from the in-profile dir.

        Our extension is loaded via --load-extension from outside the profile.
        """
        import tempfile
        from unittest.mock import patch

        tmp = Path(tempfile.mkdtemp())
        worker_dir = tmp / "worker-99"
        self._plant_extension(worker_dir, "momentumextensionid00000000000000", "5.0", "Momentum")
        self._plant_extension(
            worker_dir, "applypilotextensionid0000000000000", "2.0", "ApplyPilot Control Panel"
        )

        with (
            patch("applypilot.config.CHROME_WORKER_DIR", tmp),
            patch("applypilot.apply.chrome._suppress_restore_nag"),
            patch("applypilot.apply.chrome._remove_singleton_locks"),
            patch("applypilot.apply.chrome.shutil.copytree"),
        ):
            prefs_file = worker_dir / "Default" / "Preferences"
            prefs_file.parent.mkdir(parents=True, exist_ok=True)
            prefs_file.write_text("{}")

            from applypilot.apply.chrome import setup_worker_profile
            setup_worker_profile(99)

        ext_dir = worker_dir / "Default" / "Extensions"
        # Directory should exist but be empty
        self.assertTrue(ext_dir.exists(), "Extensions dir should be recreated")
        remaining = list(ext_dir.iterdir())
        self.assertEqual(remaining, [], f"Extensions dir should be empty, found: {remaining}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
