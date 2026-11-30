from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.conf import settings
from django.test import SimpleTestCase

from xabber_server_panel.api.api import PluginsApi


class PluginsApiTests(SimpleTestCase):

    @patch('xabber_server_panel.api.api.parse_available_modules')
    @patch('xabber_server_panel.api.api.get_xmpp_version')
    def test_get_plugins_requests_verified_compatible_catalog(
            self, get_xmpp_version, parse_available_modules):
        get_xmpp_version.return_value = '25.01\n'
        parse_available_modules.return_value = {'gallery': {}}
        source_params = {'track': 'free'}
        api = PluginsApi()
        api.response = SimpleNamespace(content=b'<response />')
        api._call_method = Mock()

        result = api.get_plugins(source_params)

        self.assertEqual(result, {'gallery': {}})
        self.assertEqual(source_params, {'track': 'free'})
        api._call_method.assert_called_once_with(
            'get',
            '/plugins/',
            {
                'track': 'free',
                'verified': 'true',
                'xabber_server_panel_version': '25.01',
                'xmpp_server_version': '25.01',
            },
        )

    @patch('xabber_server_panel.api.api.get_xmpp_version', return_value='25.01')
    def test_get_plugins_does_not_send_name_for_full_catalog(self, _):
        api = PluginsApi()
        api.response = SimpleNamespace(content=b'<response />')
        api._call_method = Mock()

        api.get_plugins()

        params = api._call_method.call_args.args[2]
        self.assertNotIn('name', params)

    @patch('xabber_server_panel.api.api.get_xmpp_version', return_value='25.01')
    def test_get_plugins_reports_invalid_xml(self, _):
        api = PluginsApi()
        api.response = SimpleNamespace(content=b'not xml')
        api._call_method = Mock()

        result = api.get_plugins()

        self.assertEqual(result, {})
        self.assertEqual(api.errors, ['Invalid plugins response.'])

    @patch('xabber_server_panel.api.api.get_xmpp_version', return_value='25.01')
    def test_get_plugins_uses_configured_http_timeout(self, _):
        response = Mock(
            ok=True,
            headers={'content-type': 'application/xml'},
            content=b'<response />',
        )
        api = PluginsApi()
        api.session.get = Mock(return_value=response)

        self.assertEqual(api.get_plugins(), {})

        api.session.get.assert_called_once()
        self.assertEqual(
            api.session.get.call_args.kwargs['timeout'],
            settings.HTTP_REQUEST_TIMEOUT,
        )
