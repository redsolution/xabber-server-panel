from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from datetime import datetime, timedelta, timezone as datetime_timezone

import jwt
import yaml
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.conf import settings
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from xabber_server_panel.base_modules.config.utils import (
    add_disco_server_info, build_disco_server_info, make_xmpp_config, set_premium_discovery,
)
from xabber_server_panel.base_modules.config.models import DiscoUrls, Module, VirtualHost
from xabber_server_panel.base_modules.modules.premium import sync_premium_entitlements, validate_premium_entitlements
from xabber_server_panel.base_modules.modules.models import (
    PluginReleaseNotification, XServicesToken,
)
from xabber_server_panel.base_modules.modules.utils import (
    get_installed_module_updates, queue_plugin_update_notifications,
    select_module_update,
)
from xabber_server_panel.base_modules.users.models import User


class PluginsPriceCollectorTests(SimpleTestCase):
    def test_package_and_included_plugin_link_to_package_without_display_price(self):
        from .utils import PluginsPriceCollector

        catalog = PluginsPriceCollector(None)._process_products([
            {'group': 'pocket', 'product_id': 'premium_server',
             'prices': [{'price': 0, 'period': 'monthly'}],
             'plugins': [{'product_id': 'gallery'}]},
            {'group': 'plugin', 'product_id': 'gallery',
             'prices': [{'price': 1, 'period': 'monthly'}]},
            {'group': 'plugin', 'product_id': 'independent',
             'prices': [{'price': 3, 'period': 'monthly'}]},
        ])

        package_link = {'price_data': None, 'subscribe_id': 'premium_server'}
        self.assertEqual(catalog['premium_server'], package_link)
        self.assertEqual(catalog['gallery'], package_link)
        self.assertEqual(catalog['independent'], {
            'price_data': {'price': 3, 'period': 'monthly'},
            'subscribe_id': 'independent',
        })


class PackageInstallationTests(TestCase):
    def setUp(self):
        from .views import DownloadModulePaid
        self.view = DownloadModulePaid()
        self.view.plugins_api = self.enterContext(patch(
            'xabber_server_panel.base_modules.modules.views.PluginsApi',
        )).return_value
        self.view.request = None
        self.view.license_key = 'fresh-license'
        self.messages = self.enterContext(patch('xabber_server_panel.base_modules.modules.views.messages'))

    def test_failed_installation_releases_only_new_booking(self):
        api = self.view.plugins_api
        api.errors = []
        api.get_access_token.return_value = {
            'access_token': 'download', 'refresh_token': 'reservation', 'pending': True,
        }
        self.view._get_access_token(12)
        api.get_access_token.assert_called_once_with(12, data={'key': 'fresh-license', 'reserve': '1'})
        api.raw_response.ok = False
        self.view._download_module(12, None, '')
        api.delete_refresh_token.assert_called_once()
        api.fetch_token.assert_called_with('reservation')

    def test_update_does_not_consume_or_cancel_a_new_instance(self):
        api = self.view.plugins_api
        api.errors = []
        api.get_plugins.return_value = {'sample_package': {'paid': {'release_id': 12}}}
        api.refresh_token.return_value = {
            'access_token': 'download', 'refresh_token': 'seat', 'pending': False,
        }
        Module.objects.create(name='sample_package', version='1', track='paid', refresh_token='seat')
        api.raw_response.ok = False
        self.view._handle_download('sample_package')
        api.get_access_token.assert_not_called()
        api.refresh_token.assert_called_once_with(12, data={'key': 'seat', 'license_key': 'fresh-license'})
        api.delete_refresh_token.assert_not_called()

    def test_empty_package_is_listed_with_its_own_purchase_link(self):
        from .utils import PluginsPriceCollector
        catalog = PluginsPriceCollector(None)._process_products([
            {'group': 'pocket', 'product_id': 'sample_package', 'plugins': []},
        ])
        self.assertEqual(catalog['sample_package']['subscribe_id'], 'sample_package')


class PremiumEntitlementTests(TestCase):
    def setUp(self):
        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.private_key = private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        self.exp = int((datetime.now(datetime_timezone.utc) + timedelta(hours=1)).timestamp())

    @override_settings(XABBER_SERVICES_LICENSE_ISSUER='accounts.xabber.com')
    def test_legacy_child_entries_are_ignored(self):
        self.setup_sync()
        self.module.jwt = 'legacy'
        self.module.expires = timezone.now() + timedelta(days=1)
        self.module.save()
        self.sync({'premium': True, 'plugins': [self.plugin()]})
        self.assertIsNone(self.module.jwt)
        self.assertIsNone(self.module.expires)
        self.instances.check_installation.assert_not_called()

    def test_invalid_module_id_does_not_publish(self):
        self.setup_sync()
        self.sync(self.plugin(signed_name='gallery'))
        self.assertIsNone(self.module.jwt)

    def test_renders_entitlement_as_disco_server_info(self):
        config = '      mod_disco: {}\n      mod_ping: {}\n'
        result = add_disco_server_info(config, build_disco_server_info({}, [{
            'uri': 'urn:xabber:plugins:example_plugin',
            'jwt': 'header.payload.signature',
            'expires': self.exp,
        }]), level=3)

        self.assertIn('name: "urn:xabber:plugins:example_plugin"', result)
        self.assertIn('- "header.payload.signature"', result)
        self.assertIn('- mod_disco', result)
        self.assertEqual(
            yaml.safe_load(result)['mod_disco']['server_info'],
            [{
                'modules': ['mod_disco'],
                'name': 'urn:xabber:plugins:example_plugin',
                'urls': ['header.payload.signature'],
            }],
        )

    def setup_sync(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.config = Path(directory.name) / 'modules.yml'
        self.enterContext(override_settings(
            XMPP_SERVER_CONFIG_PATH=directory.name,
            XMPP_SERVER_MODULES_CONFIG_FILE=self.config.name,
        ))
        VirtualHost.objects.create(name='one.example')
        VirtualHost.objects.create(name='two.example')
        XServicesToken.objects.create(
            token='services-token', jid='owner@example.com',
            expires=timezone.now() + timedelta(days=1),
        )
        self.module = Module.objects.create(name='sample_package', version='1', track='paid', refresh_token='seat')
        premium = 'xabber_server_panel.base_modules.modules.premium.'
        self.api = self.enterContext(patch(premium + 'XabberServicesApi')).return_value
        self.instances = self.enterContext(patch(premium + 'PluginsApi')).return_value
        self.instances.check_installation.return_value = {'active': True, 'refresh_token': 'seat'}
        self.api.errors = []
        self.reload = self.enterContext(patch(premium + 'EjabberdAPI')).return_value.reload_config

    def plugin(self, name='sample_package', issued=None, signed_name=None):
        token = jwt.encode({
            'iss': settings.XABBER_SERVICES_LICENSE_ISSUER,
            'iat': issued or self.exp - 3600,
            'exp': self.exp,
            'pluginid': signed_name or name,
        }, self.private_key, algorithm='RS256')
        return {'premium': True, 'productId': name, 'expires': self.exp, 'alg': 'RS256', 'jwt': token}

    def sync(self, *plugins):
        payload = {
            'iss': settings.XABBER_SERVICES_LICENSE_ISSUER,
            'exp': self.exp + 3600,
            'type': 'license_key',
        }
        if plugins:
            payload['serverEntitlements'] = list(plugins)
            payload['services'] = [
                {'type': 'pocket', 'serviceId': item.get('productId'), 'quantity': 1, 'expires': self.exp}
                for item in plugins
            ]
        self.api.license_key.return_value = {
            'license_key': jwt.encode(payload, self.private_key, algorithm='RS256'),
        }
        result = sync_premium_entitlements()
        self.module.refresh_from_db()
        return result

    def test_ordinary_plugin_cannot_replace_the_package(self):
        self.setup_sync()
        self.module.delete()
        child = Module.objects.create(name='gallery', version='1', track='paid', refresh_token='other')
        self.module = child
        self.sync(self.plugin())
        self.instances.check_installation.assert_not_called()
        self.assertNotIn('urn:xabber:plugins:', self.config.read_text())

    def test_confirmed_installation_renews_and_keeps_right_on_gallery_removal(self):
        self.setup_sync()
        child = Module.objects.create(name='gallery', version='1', track='paid', refresh_token='child')
        self.instances.check_installation.return_value = {'active': True, 'refresh_token': 'renewed'}
        self.sync(self.plugin())
        self.assertEqual(self.module.refresh_token, 'renewed')
        child.delete()
        self.assertFalse(make_xmpp_config())
        self.assertIn('urn:xabber:plugins:' + self.module.name, self.config.read_text())
        self.assertNotIn('urn:xabber:plugins:gallery', self.config.read_text())
        self.reload.assert_called_once()

    def test_only_installed_packages_survive_local_rebuilds(self):
        self.setup_sync()
        entry = self.plugin()
        self.assertEqual(len(self.sync(entry, self.plugin('missing'))), 1)
        self.assertFalse(Module.objects.filter(name='missing').exists())
        self.assertEqual(self.module.jwt, entry['jwt'])
        self.assertEqual(self.module.expires.timestamp(), self.exp)
        DiscoUrls.objects.create(module_name='gallery', host='global',
                                 items='{"gallery": "https://gallery.example/"}')
        self.assertTrue(make_xmpp_config())
        self.api.license_key.assert_called_once()
        data = yaml.safe_load(self.config.read_text())
        for host in ('one.example', 'two.example'):
            entries = data['append_host_config'][host]['modules']['mod_disco']['server_info']
            self.assertEqual([item['urls'] for item in entries],
                             [['https://gallery.example/'], [entry['jwt']]])
        self.module.delete()
        self.assertTrue(make_xmpp_config())
        self.assertNotIn(entry['jwt'], self.config.read_text())

    def test_opt_out_survives_cron_and_leaves_other_packages_and_urls_visible(self):
        self.setup_sync()
        Module.objects.create(name='other_package', version='1', track='paid', refresh_token='seat')
        DiscoUrls.objects.create(module_name='gallery', host='global',
                                 items='{"gallery": "https://gallery.example/"}')
        package = self.plugin()
        other = self.plugin('other_package')
        self.sync(package, other)
        self.assertIn(package['jwt'], self.config.read_text())
        self.reload.reset_mock()

        set_premium_discovery(self.module.name, False)
        self.assertTrue(make_xmpp_config())
        self.assertFalse(make_xmpp_config())
        updated = self.plugin(issued=self.exp - 3610)
        self.sync(updated, other)
        self.reload.assert_not_called()
        self.assertEqual(self.module.jwt, updated['jwt'])
        self.assertEqual(self.module.refresh_token, 'seat')
        self.assertEqual(self.module.expires.timestamp(), self.exp)
        yaml_text = self.config.read_text()
        self.assertNotIn(package['jwt'], yaml_text)
        self.assertEqual(yaml_text.count(other['jwt']), 2)
        self.assertEqual(yaml_text.count('https://gallery.example/'), 2)

        set_premium_discovery(self.module.name, True)
        self.assertTrue(make_xmpp_config())
        self.assertEqual(self.config.read_text().count(updated['jwt']), 2)

    def test_hidden_package_still_renews_and_expires(self):
        self.setup_sync()
        set_premium_discovery(self.module.name, False)
        self.sync(self.plugin())
        self.exp += 7200
        fresh = self.plugin(issued=self.exp - 10800)
        self.sync(fresh)
        self.assertEqual(self.module.jwt, fresh['jwt'])
        self.assertNotIn('urn:xabber:plugins:', self.config.read_text())
        self.sync()
        self.assertIsNone(self.module.jwt)
        set_premium_discovery(self.module.name, True)
        self.assertFalse(make_xmpp_config())

    def test_uses_fresh_token_and_updates_only_when_needed(self):
        self.setup_sync()
        original = self.plugin()
        self.sync(original)
        self.reload.assert_called_once()
        self.reload.reset_mock()
        before = self.config.stat().st_mtime_ns
        fresh = self.plugin(issued=self.exp - 3610)
        self.sync(original)
        self.assertEqual(self.module.jwt, original['jwt'])
        self.assertEqual(self.config.stat().st_mtime_ns, before)
        self.reload.assert_not_called()
        self.sync(fresh)
        self.assertEqual(self.module.jwt, fresh['jwt'])
        self.reload.assert_called_once()
        self.reload.reset_mock()
        Module.objects.filter(pk=self.module.pk).update(jwt='broken')
        self.sync(fresh)
        self.assertEqual(self.module.jwt, fresh['jwt'])
        self.reload.assert_not_called()
        self.exp += 7200
        renewed = self.plugin(issued=self.exp - 10800)
        self.sync(renewed)
        self.assertEqual(self.module.jwt, renewed['jwt'])
        self.reload.assert_called_once()

    def test_expiry_before_cron_and_revocation(self):
        self.setup_sync()
        self.sync(self.plugin())
        with patch('django.utils.timezone.now', return_value=self.module.expires):
            self.assertTrue(make_xmpp_config())
        self.assertNotIn('urn:xabber:plugins:', self.config.read_text())
        self.reload.reset_mock()
        self.sync()
        self.assertIsNone(self.module.jwt)
        self.assertIsNone(self.module.expires)
        self.reload.assert_not_called()
        self.sync(self.plugin())
        self.sync()
        self.assertIsNone(self.module.jwt)
        self.assertNotIn('urn:xabber:plugins:', self.config.read_text())
        self.assertEqual(self.reload.call_count, 2)

    def test_signed_id_must_match_module_and_expiry(self):
        self.setup_sync()
        uri = 'urn:xabber:plugins:' + self.module.name
        entry = self.plugin()
        entry['productId'] = uri
        self.sync(entry)
        self.assertIsNone(self.module.jwt)
        self.sync(self.plugin(signed_name=uri))
        self.assertIsNone(self.module.jwt)
        entry = self.plugin()
        entry['expires'] += 1
        self.sync(entry)
        self.assertIsNone(self.module.jwt)

    def test_rotated_key_and_expired_fresh_right(self):
        self.setup_sync()
        self.sync(self.plugin())
        old = self.module.jwt
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.private_key = key
        replacement = self.plugin()
        self.sync(replacement)
        self.assertNotEqual(old, self.module.jwt)
        self.assertEqual(self.module.jwt, replacement['jwt'])
        self.exp -= 3610
        self.sync(self.plugin())
        self.assertIsNone(self.module.jwt)
        self.assertIsNone(self.module.expires)
        self.assertNotIn('urn:xabber:plugins:', self.config.read_text())

    def test_sync_does_not_request_signing_key_or_verify_nested_signature(self):
        self.setup_sync()
        self.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        entry = self.plugin()
        self.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.sync(entry)
        self.api.license_signing_key.assert_not_called()
        self.assertEqual(self.module.jwt, entry['jwt'])
        self.instances.check_installation.assert_called_once()

    def test_preserves_template_entries_and_options(self):
        config = """      mod_disco:
        name: Discovery
        server_info:
          - name: abuse-addresses
            urls: [xmpp:abuse@example.com]
      mod_ping: {}
"""
        entries = build_disco_server_info({'gallery': 'https://gallery.example/'})
        result = yaml.safe_load(add_disco_server_info(config, entries, level=3))
        self.assertEqual(result['mod_disco']['name'], 'Discovery')
        self.assertEqual(result['mod_disco']['server_info'][0]['name'], 'abuse-addresses')
        self.assertEqual(result['mod_disco']['server_info'][1:], entries)
        self.assertEqual(result['mod_ping'], {})

    def test_outage_and_invalid_config(self):
        self.setup_sync()
        self.sync(self.plugin())
        self.api.errors = ['unavailable']
        self.sync()
        self.assertIsNone(self.module.jwt)
        self.assertIsNone(self.module.expires)
        self.assertNotIn('urn:xabber:plugins:', self.config.read_text())
        before = self.config.read_text()
        with patch('xabber_server_panel.base_modules.config.utils.get_default_xmpp_modules_config',
                   return_value='      broken: ['):
            with self.assertRaises(yaml.YAMLError):
                make_xmpp_config()
        self.assertEqual(self.config.read_text(), before)


    def test_deleted_instance_and_disconnected_plugins_remove_premium(self):
        self.setup_sync()
        self.sync(self.plugin())
        self.assertIsNotNone(self.module.jwt)
        self.instances.check_installation.return_value = None
        self.sync(self.plugin())
        self.assertIsNone(self.module.jwt)
        self.assertNotIn('urn:xabber:plugins:', self.config.read_text())

    def test_children_and_free_modules_do_not_grant_server_status(self):
        self.setup_sync()
        Module.objects.create(name='gallery', version='1', track='paid', refresh_token='other')
        self.module.track = 'free'
        self.module.save()
        self.sync(self.plugin())
        self.assertNotIn('urn:xabber:plugins:', self.config.read_text())
        self.instances.check_installation.assert_not_called()


class PluginReleaseNotificationTests(TestCase):

    def test_new_notification_is_pending_and_has_no_attempts(self):
        notification = PluginReleaseNotification.objects.create(
            plugin_name='gallery',
            version='5.12.5',
            track='free',
            recipient_jid='admin@example.com',
        )

        self.assertEqual(
            notification.status,
            PluginReleaseNotification.STATUS_PENDING,
        )
        self.assertEqual(notification.attempts, 0)
        self.assertEqual(notification.last_error, '')
        self.assertIsNone(notification.sent_at)

    def test_release_and_recipient_combination_is_unique(self):
        values = {
            'plugin_name': 'gallery',
            'version': '5.12.5',
            'track': 'free',
            'recipient_jid': 'admin@example.com',
        }
        PluginReleaseNotification.objects.create(**values)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                PluginReleaseNotification.objects.create(**values)

    def test_same_release_can_be_queued_for_another_recipient(self):
        values = {
            'plugin_name': 'gallery',
            'version': '5.12.5',
            'track': 'free',
        }
        PluginReleaseNotification.objects.create(
            recipient_jid='first@example.com',
            **values
        )
        PluginReleaseNotification.objects.create(
            recipient_jid='second@example.com',
            **values
        )

        self.assertEqual(PluginReleaseNotification.objects.count(), 2)


class PluginUpdateSelectionTests(TestCase):

    def test_free_module_prefers_newer_paid_release(self):
        module = self._module(version='24.10', track='free')
        free = self._release('24.10.2', 'free')
        paid = self._release('24.10.1', 'paid')

        selected = select_module_update(
            module,
            {'free': free, 'paid': paid},
        )

        self.assertIs(selected, paid)

    def test_free_module_falls_back_to_newer_free_release(self):
        module = self._module(version='24.10', track='free')
        free = self._release('24.10.1', 'free')

        self.assertIs(
            select_module_update(module, {'free': free}),
            free,
        )

    def test_paid_module_ignores_newer_free_release(self):
        module = self._module(version='24.10', track='paid')
        free = self._release('24.10.1', 'free')

        self.assertIsNone(
            select_module_update(module, {'free': free}),
        )

    def test_equal_and_lower_releases_are_ignored(self):
        module = self._module(version='24.10.1', track='free')

        self.assertIsNone(select_module_update(
            module,
            {
                'paid': self._release('24.10', 'paid'),
                'free': self._release('24.10.1', 'free'),
            },
        ))

    def test_catalog_is_matched_only_to_installed_modules(self):
        gallery = self._module(
            name='gallery',
            version='24.10',
            track='free',
        )
        catalog = {
            'gallery': {
                'free': self._release('24.10.1', 'free'),
            },
            'not_installed': {
                'free': self._release('24.10.1', 'free'),
            },
        }

        updates = get_installed_module_updates(
            catalog,
            installed_modules=[gallery],
        )

        self.assertEqual(len(updates), 1)
        self.assertIs(updates[0]['module'], gallery)
        self.assertEqual(updates[0]['release']['name'], 'gallery')

    def test_custom_modules_are_ignored(self):
        module = self._module(
            version='24.10',
            track='free',
            custom=True,
        )

        updates = get_installed_module_updates(
            {
                module.name: {
                    'free': self._release('24.10.1', 'free'),
                },
            },
            installed_modules=[module],
        )

        self.assertEqual(updates, [])

    @staticmethod
    def _module(
            name='gallery', version='24.10', track='free', custom=False):
        return Module(
            name=name,
            version=version,
            track=track,
            custom=custom,
        )

    @staticmethod
    def _release(version, track):
        return {
            'name': 'gallery',
            'release': version,
            'track': track,
        }


class PluginNotificationQueueTests(TestCase):

    def test_only_active_non_expired_admins_are_queued(self):
        active = self._user('active', is_admin=True)
        future = self._user(
            'future',
            is_admin=True,
            expires=timezone.now() + timedelta(hours=1),
        )
        self._user(
            'expired',
            is_admin=True,
            expires=timezone.now() - timedelta(seconds=1),
        )
        self._user('blocked', is_admin=True, status='BLOCKED')
        self._user('regular', is_admin=False)

        created = queue_plugin_update_notifications([self._update()])

        self.assertEqual(
            {item.recipient_jid for item in created},
            {active.full_jid, future.full_jid},
        )
        self.assertEqual(PluginReleaseNotification.objects.count(), 2)

    def test_repeated_poll_does_not_duplicate_notifications(self):
        self._user('admin', is_admin=True)
        update = self._update()

        first = queue_plugin_update_notifications([update])
        second = queue_plugin_update_notifications([update])

        self.assertEqual(len(first), 1)
        self.assertEqual(second, [])
        self.assertEqual(PluginReleaseNotification.objects.count(), 1)

    def test_new_release_creates_a_new_notification(self):
        self._user('admin', is_admin=True)
        first_update = self._update(version='24.10.1')
        second_update = self._update(version='24.10.2')

        queue_plugin_update_notifications([first_update])
        queue_plugin_update_notifications([second_update])

        self.assertEqual(PluginReleaseNotification.objects.count(), 2)

    @staticmethod
    def _user(username, **values):
        defaults = {
            'host': 'example.com',
            'status': 'ACTIVE',
            'is_admin': False,
        }
        defaults.update(values)
        return User.objects.create(username=username, **defaults)

    @staticmethod
    def _update(version='24.10.1', track='free'):
        return {
            'module': Module(
                name='gallery',
                version='24.10',
                track='free',
            ),
            'release': {
                'name': 'gallery',
                'release': version,
                'track': track,
            },
        }
