"""Offline contract checks for Jellyfin Google Drive mount, clean DB, and Live TV guide."""
from pathlib import Path
import shutil
import subprocess
import unittest
import yaml


CORE = Path(__file__).resolve().parents[3]
JELLYFIN_DIR = CORE / "deployments" / "jellyfin"
VALUES_PATH = JELLYFIN_DIR / "jellyfin-values.yaml"
XMLTV_PATH = JELLYFIN_DIR / "xmltv-proxy.yaml"
RCLONE_TASK_PATH = CORE / "ansible" / "tasks" / "jellyfin_rclone_mount.yml"
DEPLOY_TASK_PATH = CORE / "ansible" / "tasks" / "jellyfin_deploy.yml"
MAIN_PLAYBOOK_PATH = CORE / "ansible" / "main.yml"


def render_jellyfin_helm():
    """Render bjw-s/app-template 4.3.0 with jellyfin-values.yaml using helm."""
    cmd = [
        "helm",
        "template",
        "jellyfin",
        "app-template",
        "--repo",
        "https://bjw-s-labs.github.io/helm-charts",
        "--version",
        "4.3.0",
        "--namespace",
        "jellyfin",
        "-f",
        str(VALUES_PATH),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise AssertionError(f"helm template failed: {result.stderr.strip()}")
    return [doc for doc in yaml.safe_load_all(result.stdout) if doc]


class JellyfinGDriveContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.values = yaml.safe_load(VALUES_PATH.read_text())
        cls.rclone_task_text = RCLONE_TASK_PATH.read_text()
        cls.deploy_task_text = DEPLOY_TASK_PATH.read_text()
        cls.main_playbook_text = MAIN_PLAYBOOK_PATH.read_text()

    def test_values_pin_jellyfin_to_obiwan_and_drop_ceph_and_nextcloud_groups(self):
        pod = self.values["controllers"]["main"]["pod"]
        terms = pod["affinity"]["nodeAffinity"][
            "requiredDuringSchedulingIgnoredDuringExecution"
        ]["nodeSelectorTerms"]
        self.assertEqual(
            terms,
            [
                {
                    "matchExpressions": [
                        {
                            "key": "kubernetes.io/hostname",
                            "operator": "In",
                            "values": ["obiwan.local"],
                        }
                    ]
                }
            ],
        )
        self.assertEqual(
            pod["annotations"]["backup.velero.io/backup-volumes-excludes"],
            "media,cache",
        )
        sec = pod["securityContext"]
        self.assertEqual(sec["runAsUser"], 1000)
        self.assertEqual(sec["runAsGroup"], 1000)
        self.assertEqual(sec["fsGroup"], 1000)
        self.assertNotIn(33, sec.get("supplementalGroups", []))

    def test_values_use_non_ceph_config_emptydir_cache_and_readonly_hostpath_media(self):
        persistence = self.values["persistence"]
        config_sc = persistence["config"]["storageClass"]
        self.assertFalse(
            config_sc.startswith("ceph-"),
            f"Jellyfin config must not use Ceph storageClass: {config_sc}",
        )
        self.assertEqual(persistence["cache"]["type"], "emptyDir")
        media = persistence["media"]
        self.assertEqual(media["type"], "hostPath")
        self.assertEqual(media["hostPath"], "/mnt/gdrive-homemedia")
        self.assertEqual(
            media["globalMounts"],
            [
                {
                    "path": "/media",
                    "readOnly": True,
                    "mountPropagation": "HostToContainer",
                }
            ],
        )

    def test_dormant_hdhomerun_hls_and_cephfs_static_pv_are_removed_and_xmltv_kept(self):
        self.assertFalse((JELLYFIN_DIR / "hdhomerun-hls.yaml").exists())
        self.assertFalse((JELLYFIN_DIR / "static-pv.yaml").exists())
        self.assertFalse((JELLYFIN_DIR / "ro-pvc.yaml").exists())
        self.assertFalse(
            (CORE / "ansible" / "tasks" / "jellyfin_hdhomerun_hls_deploy.yml").exists()
        )
        self.assertNotIn("jellyfin_hdhomerun_hls_deploy.yml", self.main_playbook_text)
        self.assertNotIn("jellyfin-nextcloud-media-ro", self.deploy_task_text)
        self.assertNotIn("jellyfin-media-ro", self.deploy_task_text)
        self.assertTrue(XMLTV_PATH.is_file(), "xmltv-proxy.yaml must be retained")

    def test_rclone_mount_task_enforces_readonly_isolation_and_no_log(self):
        tasks = yaml.safe_load(self.rclone_task_text)
        self.assertIsInstance(tasks, list)
        self.assertIn("scope = drive.readonly", self.rclone_task_text)
        self.assertIn("root_folder_id = {{ gdrive_homemedia_folder_id }}", self.rclone_task_text)
        self.assertIn("--read-only", self.rclone_task_text)
        self.assertIn("--allow-other", self.rclone_task_text)
        self.assertIn("--vfs-cache-mode full", self.rclone_task_text)
        self.assertIn("no_log: true", self.rclone_task_text)
        self.assertIn("jellyfin_rclone_mount.yml", self.main_playbook_text)

    @unittest.skipUnless(shutil.which("helm"), "helm CLI not installed locally (enforced in CI)")
    def test_helm_rendered_deployment_matches_external_contract(self):
        docs = render_jellyfin_helm()
        deployments = [d for d in docs if d["kind"] == "Deployment"]
        pvcs = [d for d in docs if d["kind"] == "PersistentVolumeClaim"]
        self.assertEqual(len(deployments), 1)
        pod_spec = deployments[0]["spec"]["template"]["spec"]
        pod_meta = deployments[0]["spec"]["template"]["metadata"]

        self.assertEqual(
            pod_meta["annotations"]["backup.velero.io/backup-volumes-excludes"],
            "media,cache",
        )
        self.assertEqual(pod_spec["securityContext"]["fsGroup"], 1000)

        app = next(c for c in pod_spec["containers"] if c["name"] == "app")
        media_mount = next(m for m in app["volumeMounts"] if m["mountPath"] == "/media")
        self.assertTrue(media_mount["readOnly"])
        self.assertEqual(media_mount["mountPropagation"], "HostToContainer")

        media_vol = next(v for v in pod_spec["volumes"] if v["name"] == "media")
        self.assertEqual(media_vol["hostPath"]["path"], "/mnt/gdrive-homemedia")

        for pvc in pvcs:
            sc = pvc["spec"].get("storageClassName", "")
            self.assertFalse(sc.startswith("ceph-"), f"PVC {pvc['metadata']['name']} still uses Ceph: {sc}")


if __name__ == "__main__":
    unittest.main()
