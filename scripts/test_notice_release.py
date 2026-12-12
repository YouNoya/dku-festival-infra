"""Offline checks for the initial and incremental API deployment packages."""
import io
import re
import shlex
import tarfile
import unittest
from unittest.mock import patch

import deploy_notice_vm as vm


def update_archive():
    # Exercise the production packager without connecting to a VM.
    with patch.object(vm, "run_remote", return_value="/tmp/notice-api-release.12345678") as remote:
        vm.update_api(None, 4)
    payload, = [call.kwargs["payload"] for call in remote.call_args_list if "payload" in call.kwargs]
    return tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz")


class ReleaseTests(unittest.TestCase):
    def test_festival_files_match_explicit_allowlist(self):
        folder = vm.ROOT / "notice-api" / "festival"
        actual = {p.relative_to(folder.parent).as_posix() for p in folder.rglob("*") if p.is_file()}
        self.assertIn("festival/assets/campus-stage.webp", actual)
        self.assertSetEqual(actual, {p for p in vm.API_IMAGE_FILES if p.startswith("festival/")})

    def test_initial_and_update_payloads_have_identical_api_files(self):
        payload = vm.release_payload(vm.RELEASE_FILES)
        with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as initial, update_archive() as update:
            first = set(initial.getnames()) - {
                "deploy/bootstrap-notice-vm.sh", "deploy/start-notice-vm.sh", "notice-api/schema.sql",
            }
            self.assertEqual(first, set(update.getnames()) - {"deploy/update-notice-api.sh"})
            for name in first:
                self.assertEqual(initial.extractfile(name).read(), update.extractfile(name).read(), name)

    def test_updater_copies_backs_up_and_cleans_every_packaged_file(self):
        with update_archive() as archive:
            updater = "deploy/update-notice-api.sh"
            script = archive.extractfile(updater).read().decode()
            manifest = re.search(r"(?ms)^files=\(\n(.*?)^\)$", script)
            self.assertIsNotNone(manifest, "Update the test if the Bash file manifest changes")
            self.assertCountEqual(shlex.split(manifest[1]), [p for p in archive.getnames() if p != updater])


if __name__ == "__main__":
    unittest.main()
