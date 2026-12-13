import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from preferences import startup_command
from runtime_support import configure_logging, report_crash, smoke_test
import build_windows


class PackagingTests(unittest.TestCase):
    def test_frozen_startup_ignores_temporary_script(self):
        with tempfile.TemporaryDirectory(prefix='WiFi Pilot ') as directory:
            exe=Path(directory).resolve()/'WiFiPilot.exe'; exe.touch()
            self.assertEqual(startup_command(exe,'missing.py',frozen=True),f'"{exe}" --startup')

    def test_frozen_missing_executable(self):
        with self.assertRaises(ValueError): startup_command('missing.exe',frozen=True)

    def test_source_requires_script(self):
        with tempfile.TemporaryDirectory() as directory:
            exe=Path(directory)/'python.exe'; exe.touch()
            with self.assertRaises(ValueError): startup_command(exe,frozen=False)

    def test_frozen_long_path(self):
        with tempfile.TemporaryDirectory() as directory:
            parent=Path(directory)/('a'*130)/('b'*130)
            # Avoid requiring extended-length path support on Windows.
            with patch('preferences.Path.resolve',return_value=parent/'WiFiPilot.exe'), patch('preferences.Path.is_file',return_value=True):
                with self.assertRaises(ValueError): startup_command('stub.exe',frozen=True)

    def test_bounded_logging(self):
        logger=logging.getLogger('wifipilot'); old=logger.handlers[:]
        for h in old: logger.removeHandler(h)
        try:
            with tempfile.TemporaryDirectory() as directory:
                try:
                    configure_logging(directory); configure_logging(directory)
                    self.assertEqual(len(logger.handlers),1)
                    self.assertEqual(logger.handlers[0].maxBytes,512*1024)
                    self.assertEqual(logger.handlers[0].backupCount,2)
                    logger.info('diagnostic test')
                    self.assertIn('diagnostic test',(Path(directory)/'diagnostics.log').read_text(encoding='utf-8'))
                finally:
                    for h in logger.handlers[:]: logger.removeHandler(h); h.close()
        finally:
            for h in old: logger.addHandler(h)

    def test_packaging_assets_present(self):
        for name in ('requirements-build.txt','freeze_windows.py','version_info.txt','Kaldir.ps1','Kaldir.cmd','Kur.cmd','EXE-Olustur.cmd'):
            self.assertTrue((build_windows.ROOT/name).is_file(),name)

    def test_build_version_metadata(self):
        self.assertIn(build_windows.VERSION,(build_windows.ROOT/'version_info.txt').read_text())

if __name__=='__main__': unittest.main()
