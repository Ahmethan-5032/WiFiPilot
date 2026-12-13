"""No network, computer settings or real application files are touched by this suite."""
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import Mock, patch

import auto_update as u
import update_install as install
from dashboard_layout import configure_theme
from release_center import ReleaseCenter


def row(tag, preview=False):
    return dict(tag_name=tag, draft=False, prerelease=preview, assets=[
        dict(name=u.MANIFEST, state='uploaded'),
        dict(name=u.exe_name(tag), size=3, state='uploaded', digest='sha256:' + 'c'*64)])


class Discovery(unittest.TestCase):
    def test_numeric_order(self):
        self.assertEqual(u.latest([row('v4.2'), row('v4.10'), row('v4.9')], '4.1').tag, 'v4.10')

    def test_major_update(self):
        self.assertEqual(u.latest([row('v5.0'), row('v4.1')], '4.0').tag, 'v5.0')

    def test_no_downgrade_or_equal(self):
        self.assertIsNone(u.latest([row('v3.9'), row('v4.0')], '4.0.0'))

    def test_preview_to_stable(self):
        self.assertEqual(u.latest([row('v4.0')], '4.0.0-preview').tag, 'v4.0')

    def test_stable_skips_previews(self):
        self.assertIsNone(u.latest([row('v4.2-preview'), row('v4.3', True)], '4.1'))

    def test_preview_sees_previews(self):
        self.assertTrue(u.latest([row('v4.1-preview', True)], '4.0-preview').compatible)

    def test_drafts_invalid_and_non_release_tags(self):
        self.assertIsNone(u.latest([None, {}, dict(row('v5.0'), draft=True),
            dict(row('v5.0'), tag_name='v9.0/../xx'), dict(row('v5.0'), tag_name='v99.0-beta')], '3.2.2-preview'))

    def test_unsupported_package_is_manual_only(self):
        for assets in ([], None, [row('v5.0')['assets'][1]], [{'name': []}]):
            self.assertFalse(u.latest([dict(row('v5.0'), assets=assets)], '3.2.2-preview').compatible)

    def test_invalid_size_digest_and_status(self):
        for bad in (dict(size=-1), dict(size=True), dict(size=u.MAX_EXE+1), dict(digest='xyz'),
                    dict(state='failed')):
            r = row('v4.1')
            r['assets'][1].update(bad)
            self.assertFalse(u.latest([r], '3.2.2-preview').compatible)

    def test_untrusted_redirects(self):
        handler = u.GitHubRedirect()
        for dest in ('http://github.com/a', 'https://github.com.evil.invalid/file',
                     'https://github.com@evil.invalid/', 'file:///C:/test', 'https://localhost'):
            with self.assertRaises(u.UpdateError):
                handler.redirect_request(None, None, 302, None, None, dest)

    def test_bounded_read_without_content_length(self):
        response = io.BytesIO(b'12345')
        response.status, response.headers = 200, {}
        with patch('urllib.request.build_opener') as opener:
            opener.return_value.open.return_value = response
            with self.assertRaises(u.UpdateError):
                u.fetch(u.API, 4)

    def test_discovery_requests_metadata_only(self):
        with patch.object(u, 'fetch', return_value=json.dumps([row('v4.2')])) as fetch:
            self.assertTrue(u.check('3.2.2-preview').compatible)
            fetch.assert_called_once_with(u.API, 4 * 1024 * 1024)


class SignedDownload(unittest.TestCase):
    # Public signature over the previous test-signed release, never a signing key.
    previous = {"tag":"v3.2.1-preview","size":14427000,"sha256":"a35556d38f24dc9f1210ac50c96be32d963b9d888f34dbdd5494772487414a57","signature":"pd7yjY4VlD8W6oxt82CWwEJ/KxauNzo11YHyp11kpNJX+FIKgkIqQou+m09Er5dMpSde5AB++x5McUiRb40fi9Z6N9c7qM8KFBG509xTzowFUVKWZMQXS43M+24ypg9uPuc9uY+wL+GPcZSlhCNnQH87TzGL5PSqais2r+f2vMs/8cDh73/V728ACpVS4kjArDxMhdLGcSsb0SbHE9bF5nQl0m7QEEmy19cjY9tAEfYersXv5hWog/skV2hyOHK+j/dY26GO5T15nK6Bg9kPVpRWd0nor5Rai3n0rl0Yii7OcOr8IIrNAjJNf1JjPPY5ltKQA73mF5hvY8AsCOQ22yXoZa6MXXHiUMFRfkvVRT2GeX04uB2ARSRAcQ9kQgE9zOmI00LOBDNvQWNpRvo0mSTkTlhulztvSNohrckP+qrCXoRxw45gTbWl+pZBU0ScVjbfbsw7x2aU80tCPu5NBk02nqZbWBct3xNj2CM+J+9nnCiulTdER4079UldmSr4"}

    def setUp(self):
        self.release = u.Release('v4.0', 3, hashlib.sha256(b'abc').hexdigest())

    @unittest.skipUnless(os.name == 'nt', 'Windows CNG')
    def test_valid_windows_signature_and_tampering(self):
        self.assertEqual(u.authenticate(json.dumps(self.previous), self.previous['tag']).digest,
                         self.previous['sha256'])
        for change in (dict(size=123), dict(tag='v5.0'), dict(sha256='f'*64),
                       dict(signature='A'*512), dict(signature='!')):
            signed = dict(self.previous, **change)
            with self.assertRaises(u.UpdateError):
                u.authenticate(json.dumps(signed), signed['tag'])

    def test_malformed_metadata(self):
        for raw in (b'{}', b'[]', b'0', b'x'*4097, b'{', b'\xff', b'{"tag":"v5.0"}'):
            with self.assertRaises(u.UpdateError):
                u.authenticate(raw, 'v5.0')

    def test_bad_manifest_prevents_exe_download(self):
        with patch.object(u, 'fetch', return_value=b'{}') as fetch:
            with self.assertRaises(u.UpdateError):
                u.download(self.release, Mock(), '3.2.2-preview')
            self.assertEqual(fetch.call_count, 1)

    def test_tampered_or_truncated_executable(self):
        for body in (b'a', b'abd'):
            with patch.object(u, 'fetch', side_effect=[b'{}', body]), \
                    patch.object(u, 'authenticate', return_value=self.release):
                with self.assertRaises(u.UpdateError):
                    u.download(self.release, Mock(), '3.2.2-preview')

    def test_only_official_asset_paths_used(self):
        with patch.object(u, 'fetch', side_effect=[b'{}', b'abc']) as fetch, \
                patch.object(u, 'authenticate', return_value=self.release):
            self.assertEqual(u.download(self.release, Mock(), '3.2.2-preview')[1], b'abc')
            urls = [call.args[0] for call in fetch.call_args_list]
            self.assertEqual(urls, [u.RELEASES+'/download/v4.0/'+name
                                    for name in [u.MANIFEST, u.exe_name('v4.0')]])

    def test_no_replay(self):
        with patch.object(u, 'fetch') as fetch:
            with self.assertRaises(u.UpdateError):
                u.download(self.release, Mock(), '4.0')
            fetch.assert_not_called()

    def test_git_digest_disagreement(self):
        with patch.object(u, 'fetch', return_value=b'{}') as fetch, \
                patch.object(u, 'authenticate', return_value=self.release):
            with self.assertRaises(u.UpdateError):
                u.download(u.Release('v4.0', 3, 'd'*64), Mock(), '3.2.2-preview')
            self.assertEqual(fetch.call_count, 1)


class LocalFiles(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve()
        self.target = self.folder / 'WiFiPilot.exe'
        self.target.write_bytes(b'old')
        self.before = install.file_hash(self.target)
        self.stage = self.folder / 'WiFiPilot-update-1234abcd'
        self.stage.mkdir()
        self.helper = self.stage / 'WiFiPilot.exe'
        self.helper.write_bytes(b'new')
        self.release = u.Release('v4.0', 3, install.file_hash(self.helper))

    def test_disabled_persists_and_history_bounded(self):
        store = u.UpdateStore(self.folder)
        self.assertTrue(store.enabled)
        store.save(False, [])
        for n in range(32):
            store.record('v4.0', str(n))
        saved = u.UpdateStore(self.folder)
        self.assertFalse(saved.enabled)
        self.assertEqual(len(saved.history), 30)
        self.assertEqual(saved.history[0][2], '31')

    def test_corrupt_preference_does_not_silently_enable(self):
        (self.folder / 'updates.json').write_bytes(b'{')
        self.assertFalse(u.UpdateStore(self.folder).enabled)

    def test_preserves_settings_approved_and_database(self):
        settings, approved = self.folder/'preferences.json', self.folder/'approved.json'
        settings.write_bytes(b'{"animations":false}')
        approved.write_bytes(b'["6162"]')
        db = self.folder/'usage.sqlite3'
        con = sqlite3.connect(db)
        con.execute('create table samples(value int)')
        con.execute('insert into samples values (123)')
        con.commit()
        con.close()
        snapshot = [p.read_bytes() for p in (settings, approved, db)]
        with patch.object(install, 'product_version', return_value='4.0'), patch.object(install, 'spawn') as launch:
            install.replace_and_test(self.helper, self.target, self.before, self.release)
            launch.assert_called_once_with(self.target, '--self-test', wait=True)
        self.assertEqual(self.target.read_bytes(), b'new')
        self.assertEqual(snapshot, [p.read_bytes() for p in (settings, approved, db)])

    def test_rollback_on_failed_self_test(self):
        with patch.object(install, 'product_version', return_value='4.0'), \
                patch.object(install, 'spawn', side_effect=subprocess.CalledProcessError(1, 'test')):
            with self.assertRaises(subprocess.CalledProcessError):
                install.replace_and_test(self.helper, self.target, self.before, self.release)
        self.assertEqual(self.target.read_bytes(), b'old')

    def test_wrong_target_not_overwritten(self):
        with patch.object(install, 'product_version', return_value='4.0'):
            with self.assertRaises(u.UpdateError):
                install.replace_and_test(self.helper, self.target, 'x'*64, self.release)
        self.assertEqual(self.target.read_bytes(), b'old')

    def test_bad_staged_file_not_run(self):
        self.helper.write_bytes(b'xyz')
        with patch.object(install, 'spawn') as launch:
            with self.assertRaises(u.UpdateError):
                install.replace_and_test(self.helper, self.target, self.before, self.release)
            launch.assert_not_called()
        self.assertEqual(self.target.read_bytes(), b'old')

    def test_cleanup_is_scoped(self):
        install.discard(self.folder)
        install.cleanup(self.target, '../WiFiPilot-update-1234abcd')
        install.cleanup(self.target, self.stage.name)
        self.assertTrue(self.target.exists())
        self.assertTrue(self.helper.exists())


class CenterTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(self.root.destroy)
        self.root.withdraw()
        configure_theme(self.root, ttk)
        self.ui = ReleaseCenter(self.root, tk, ttk, Mock(), Path(temp.name), Mock(return_value=True),
                                Mock(return_value=True), Mock())
        self.ui.frozen = True
        self.update = u.Release('v4.1', 300, 'c'*64)

    def test_disabled_skips_start_manual_available(self):
        self.ui.enabled.set(False)
        self.ui.toggle()
        with patch.object(self.ui, 'run') as run:
            self.ui.start()
            run.assert_not_called()
            self.ui.check()
            run.assert_called_once_with('manual', u.check)

    def test_auto_check_notifies_once_without_download(self):
        with patch.object(self.ui, 'run') as run:
            self.ui.start()
            self.ui.start()
            run.assert_called_once_with('auto', u.check)
            self.ui.job = 'auto'
            self.ui.events.put(('done', self.update))
            self.ui.tick()
            self.ui.notify.assert_called_once_with('v4.1')
            self.ui.dialogs.askyesno.assert_not_called()
            self.ui.close.assert_not_called()

    def test_denied_does_not_download(self):
        self.ui.open()
        self.ui.release = self.update
        self.ui.dialogs.askyesno.return_value = False
        with patch.object(self.ui, 'run') as run:
            self.ui.approve()
            run.assert_not_called()
        self.assertEqual(self.ui.store.history[0][2], 'Ertelendi')

    def test_approved_starts_download_only_after_prompt(self):
        self.ui.open()
        self.ui.release = self.update
        self.ui.dialogs.askyesno.return_value = True
        with patch.object(self.ui, 'run') as run:
            self.ui.approve()
            self.assertEqual(run.call_args.args[0], 'download')
            self.ui.close.assert_not_called()

    def test_busy_waits_for_user(self):
        self.ui.open()
        self.ui.idle.return_value = False
        self.ui.release = self.update
        self.ui.job = 'download'
        self.ui.events.put(('done', (b'raw', b'body')))
        self.ui.tick()
        self.ui.close.assert_not_called()
        self.assertIsNotNone(self.ui.package)
        self.assertEqual(self.ui.install.cget('text'), 'Kur ve yeniden başlat')

    def test_source_does_not_replace_python(self):
        self.ui.frozen = False
        self.ui.release = self.update
        self.ui.open()
        self.ui.approve()
        self.ui.dialogs.askyesno.assert_not_called()
        self.assertEqual(str(self.ui.install.cget('state')), 'disabled')

    def test_helper_only_starts_after_orderly_shutdown(self):
        self.ui.open()
        self.ui.release = self.update
        plan = (Path('helper.exe'), 'WiFiPilot.exe', '3.2.2-preview', 'd'*64)
        self.ui.job = 'download'
        self.ui.events.put(('done', (b'raw', b'body')))
        with patch.object(install, 'prepare', return_value=plan), patch.object(install, 'handoff') as handoff:
            self.ui.tick()
            self.ui.close.assert_called_once()
            handoff.assert_not_called()
            self.ui.launch()
            handoff.assert_called_once_with(plan, self.update)

    def test_opt_out_during_check_suppresses_notification(self):
        self.ui.job = 'auto'
        self.ui.enabled.set(False)
        self.ui.toggle()
        self.ui.events.put(('done', self.update))
        self.ui.tick()
        self.ui.notify.assert_not_called()
        self.assertIsNone(self.ui.release)

    def test_network_error_releases_buttons(self):
        self.ui.open()
        self.ui.job = 'manual'
        self.ui.events.put(('error', 'Bağlantı kurulamadı.'))
        self.ui.tick()
        self.assertIsNone(self.ui.job)
        self.assertEqual(str(self.ui.manual.cget('state')), 'normal')
        self.assertEqual(self.ui.store.history[0][2], 'Kontrol başarısız')
