from django.db import IntegrityError, transaction
from django.test import TestCase

from xabber_server_panel.base_modules.config.models import Module
from xabber_server_panel.base_modules.modules.models import (
    PluginReleaseNotification,
)

from xabber_server_panel.base_modules.modules.utils import (
    get_installed_module_updates, select_module_update,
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
