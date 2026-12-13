import unittest
from unittest.mock import Mock
from release_center import release_url, open_releases, DEFAULT_REPOSITORY
from adapter_capabilities import reported_standards, format_report

class ReleaseCenterTests(unittest.TestCase):
    def test_official_repository(self):
        self.assertEqual(release_url(DEFAULT_REPOSITORY), 'https://github.com/Ahmethan-5032/WiFiPilot/releases')
    def test_repository(self):
        self.assertEqual(release_url('example/WiFiPilot'), 'https://github.com/example/WiFiPilot/releases')
    def test_trim(self):
        self.assertEqual(release_url('  example/WiFiPilot  '), 'https://github.com/example/WiFiPilot/releases')
    def test_reject_external_or_assets(self):
        for v in ('https://example.com/a','a/b/releases/download/x','a/b?c=d','a/b#x','a/b\\c','a/..','a/.','a/b%2f','a/b\nq','a@b/c',None,'a/'+'x'*101):
            with self.subTest(v=v), self.assertRaises(ValueError): release_url(v)
    def test_open_browser_only(self):
        opener=Mock(return_value=True)
        self.assertTrue(open_releases('example/WiFiPilot',opener)); opener.assert_called_once_with('https://github.com/example/WiFiPilot/releases')
    def test_reject_before_opening(self):
        opener=Mock()
        with self.assertRaises(ValueError): open_releases('https://evil.test',opener)
        opener.assert_not_called()
    def test_report_radio_tokens(self):
        self.assertEqual(reported_standards('802.11ac 802.11ax 802.11be 802.11beX'), ('802.11ac','802.11ax','802.11be'))
    def test_no_implicit_wifi7(self):
        self.assertEqual(reported_standards('Intel Wi-Fi 7 BE202'), ())
    def test_failure_not_reported_as_support(self):
        report=format_report([('Sürücü bilgileri',1,'802.11be')])
        self.assertNotIn('Çıktıda görülen standartlar:',report)
        self.assertIn('Başarısız',report)
    def test_success_report(self):
        report=format_report([('Sürücü bilgileri',0,'802.11ax 802.11be')])
        self.assertIn('Çıktıda görülen standartlar: 802.11ax, 802.11be',report)
        self.assertIn('tek başına yeterli değildir',report)
