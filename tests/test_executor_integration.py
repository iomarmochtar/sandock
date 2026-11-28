"""Integration test for executor functionality in volume backups"""
import unittest
from unittest import mock
from sandock.config import MainConfig, Volume
from sandock.volume import VolumeMgr, BackupMgr
from helpers import dummy_main_cfg


class TestExecutorIntegration(unittest.TestCase):
    # Integration tests for executor feature across all components

    def test_volume_config_with_executor(self) -> None:
        # Test that Volume config accepts executor parameter
        vol = Volume(executor="apple_container")
        self.assertEqual(vol.executor, "apple_container")

    def test_main_config_loads_volume_executor(self) -> None:
        # Test that MainConfig properly loads volume executor from dict
        cfg = MainConfig(
            backup=dict(no_password=True),
            programs=dict(pydev=dict(image="python:3.11", exec="python3")),
            volumes=dict(
                my_vol=dict(executor="apple_container"),
                default_vol=dict()
            )
        )
        
        self.assertEqual(cfg.volumes["my_vol"].executor, "apple_container")
        self.assertIsNone(cfg.volumes["default_vol"].executor)

    def test_backup_mgr_uses_volume_executor(self) -> None:
        # Test that BackupMgr determines and uses volume executor
        cfg = dummy_main_cfg(
            backup=dict(no_password=True),
            volumes=dict(test_vol=dict(executor="apple_container"))
        )
        vol_mgr = VolumeMgr(cfg=cfg)
        backup_mgr = BackupMgr(vol_mgr=vol_mgr)
        
        # Test determine_volume_executor
        executor = backup_mgr.determine_volume_executor(vol_name="test_vol")
        self.assertEqual(executor, "apple_container")
        
        # Test get_docker_bin
        docker_bin = backup_mgr.get_docker_bin(executor=executor)
        self.assertEqual(docker_bin, "container")

    def test_backup_mgr_cli_executor_override(self) -> None:
        # Test that CLI executor override works
        cfg = dummy_main_cfg(
            backup=dict(no_password=True),
            volumes=dict(test_vol=dict(executor="default"))
        )
        vol_mgr = VolumeMgr(cfg=cfg)
        
        # CLI override should take precedence
        backup_mgr = vol_mgr.get_backup_mgr(executor="apple_container")
        self.assertEqual(backup_mgr._executor, "apple_container")
        
        docker_bin = backup_mgr.get_docker_bin()
        self.assertEqual(docker_bin, "container")

    def test_single_program_executor_inheritance(self) -> None:
        # Test that volume inherits executor from single program
        cfg = dummy_main_cfg(
            backup=dict(no_password=True),
            program_kwargs=dict(
                executor="apple_container",
                volumes=["shared_vol:/data"]
            )
        )
        vol_mgr = VolumeMgr(cfg=cfg)
        backup_mgr = BackupMgr(vol_mgr=vol_mgr)
        
        executor = backup_mgr.determine_volume_executor(vol_name="shared_vol")
        self.assertEqual(executor, "apple_container")

    def test_multiple_programs_no_inheritance(self) -> None:
        # Test that volume doesn't inherit when multiple programs use it
        cfg = MainConfig(
            backup=dict(no_password=True),
            programs=dict(
                prog1=dict(
                    image="test:1.0",
                    exec="test",
                    executor="apple_container",
                    volumes=["shared_vol:/data1"]
                ),
                prog2=dict(
                    image="test:2.0",
                    exec="test2",
                    volumes=["shared_vol:/data2"]
                )
            )
        )
        vol_mgr = VolumeMgr(cfg=cfg)
        backup_mgr = BackupMgr(vol_mgr=vol_mgr)
        
        executor = backup_mgr.determine_volume_executor(vol_name="shared_vol")
        self.assertIsNone(executor)

    def test_executor_priority_order(self) -> None:
        # Test executor priority: volume config > program executor
        cfg = MainConfig(
            backup=dict(no_password=True),
            programs=dict(
                prog1=dict(
                    image="test:1.0",
                    exec="test",
                    executor="default",
                    volumes=["my_vol:/data"]
                )
            ),
            volumes=dict(
                my_vol=dict(executor="apple_container")
            )
        )
        vol_mgr = VolumeMgr(cfg=cfg)
        backup_mgr = BackupMgr(vol_mgr=vol_mgr)
        
        executor = backup_mgr.determine_volume_executor(vol_name="my_vol")
        self.assertEqual(executor, "apple_container", 
                        "Volume config should override program executor")


if __name__ == "__main__":
    unittest.main()
