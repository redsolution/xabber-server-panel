from datetime import datetime, timedelta, timezone as datetime_timezone

import jwt
import yaml
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from xabber_server_panel.base_modules.config.utils import (
    add_disco_server_info, build_disco_server_info,
)
from xabber_server_panel.base_modules.config.models import Module
from xabber_server_panel.base_modules.modules.premium import validate_premium_entitlements
from xabber_server_panel.base_modules.modules.models import (
    PluginReleaseNotification,
)
from xabber_server_panel.base_modules.modules.utils import (
    get_installed_module_updates, queue_plugin_update_notifications,
    select_module_update,
)
from xabber_server_panel.base_modules.users.models import User


class PremiumEntitlementTests(SimpleTestCase):
    def setUp(self):
        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.private_key = private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        self.public_key = private_key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        self.exp = int((datetime.now(datetime_timezone.utc) + timedelta(hours=1)).timestamp())

    @override_settings(XABBER_SERVICES_LICENSE_ISSUER='accounts.xabber.com')
    def test_validates_short_plugin_id_and_nested_token(self):
        nested = jwt.encode(
            {
                'iss': 'accounts.xabber.com',
                'iat': self.exp - 3600,
                'exp': self.exp,
                'pluginid': 'example_plugin',
            },
            self.private_key,
            algorithm='RS256',
        )
        outer = jwt.encode(
            {
                'iss': 'accounts.xabber.com',
                'exp': self.exp,
                'type': 'license_key',
                'serverEntitlements': [{
                    'premium': True,
                    'plugins': [{
                        'pluginId': 'example_plugin',
                        'expires': self.exp,
                        'alg': 'RS256',
                        'jwt': nested,
                    }],
                }],
            },
            self.private_key,
            algorithm='RS256',
        )

        self.assertEqual(
            validate_premium_entitlements(outer, self.public_key),
            [{
                'uri': 'urn:xabber:plugins:example_plugin',
                'jwt': nested,
                'expires': self.exp,
            }],
        )

    @override_settings(XABBER_SERVICES_LICENSE_ISSUER='accounts.xabber.com')
    def test_drops_nested_token_with_mismatched_plugin_id(self):
        nested = jwt.encode(
            {
                'iss': 'accounts.xabber.com',
                'iat': self.exp - 3600,
                'exp': self.exp,
                'pluginid': 'another_plugin',
            },
            self.private_key,
            algorithm='RS256',
        )
        outer = jwt.encode(
            {
                'iss': 'accounts.xabber.com',
                'exp': self.exp,
                'type': 'license_key',
                'serverEntitlements': [{
                    'premium': True,
                    'plugins': [{
                        'pluginId': 'example_plugin',
                        'expires': self.exp,
                        'alg': 'RS256',
                        'jwt': nested,
                    }],
                }],
            },
            self.private_key,
            algorithm='RS256',
        )

        self.assertEqual(validate_premium_entitlements(outer, self.public_key), [])

    def test_renders_entitlement_as_disco_server_info(self):
        config = '      mod_disco: {}\n      mod_ping: {}\n'
        result = add_disco_server_info(config, build_disco_server_info({}, [{
            'uri': 'urn:xabber:plugins:example_plugin',
            'jwt': 'header.payload.signature',
            'expires': self.exp,
        }]), level=3)

        self.assertEqual(
            yaml.safe_load(result)['mod_disco']['server_info'],
            [{
                'modules': ['mod_disco'],
                'name': 'urn:xabber:plugins:example_plugin',
                'urls': ['header.payload.signature'],
            }],
        )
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
