from contextlib import nullcontext
from unittest.mock import patch

from django.core.management import call_command
from django.test import SimpleTestCase

from xabber_server_panel.base_modules.modules.management.commands import (
    sync_plugins_versions,
)


COMMAND_PATH = (
    'xabber_server_panel.base_modules.modules.management.commands.'
    'sync_plugins_versions'
)


class SyncPluginsVersionsCommandTests(SimpleTestCase):

    @patch(f'{COMMAND_PATH}.deliver_queued_plugin_notifications')
    @patch(f'{COMMAND_PATH}.queue_plugin_update_notifications')
    @patch(f'{COMMAND_PATH}.get_installed_module_updates')
    @patch(f'{COMMAND_PATH}.PluginsApi')
    @patch(
        f'{COMMAND_PATH}.acquire_sync_lock',
        return_value=nullcontext(True),
    )
    def test_command_discovers_queues_and_delivers(
            self, acquire_lock, plugins_api_class, get_updates,
            queue_notifications, deliver):
        api = plugins_api_class.return_value
        api.errors = []
        api.get_plugins.return_value = {'gallery': {}}
        get_updates.return_value = [{'release': {}}]

        call_command('sync_plugins_versions')

        api.get_plugins.assert_called_once_with()
        get_updates.assert_called_once_with({'gallery': {}})
        queue_notifications.assert_called_once_with([{'release': {}}])
        deliver.assert_called_once_with()

    @patch(f'{COMMAND_PATH}.logger.warning')
    @patch(f'{COMMAND_PATH}.deliver_queued_plugin_notifications')
    @patch(f'{COMMAND_PATH}.queue_plugin_update_notifications')
    @patch(f'{COMMAND_PATH}.PluginsApi')
    @patch(
        f'{COMMAND_PATH}.acquire_sync_lock',
        return_value=nullcontext(True),
    )
    def test_api_error_skips_discovery_but_delivers_existing_queue(
            self, acquire_lock, plugins_api_class, queue_notifications,
            deliver, warning):
        api = plugins_api_class.return_value
        api.errors = ['Connection error.']
        api.get_plugins.return_value = {}

        call_command('sync_plugins_versions')

        queue_notifications.assert_not_called()
        deliver.assert_called_once_with()
        warning.assert_called_once()

    @patch(f'{COMMAND_PATH}.logger.warning')
    @patch(f'{COMMAND_PATH}.deliver_queued_plugin_notifications')
    @patch(f'{COMMAND_PATH}.queue_plugin_update_notifications')
    @patch(f'{COMMAND_PATH}.PluginsApi')
    @patch(
        f'{COMMAND_PATH}.acquire_sync_lock',
        return_value=nullcontext(True),
    )
    def test_unexpected_discovery_error_does_not_block_delivery(
            self, acquire_lock, plugins_api_class, queue_notifications,
            deliver, warning):
        plugins_api_class.side_effect = RuntimeError('temporary failure')

        call_command('sync_plugins_versions')

        queue_notifications.assert_not_called()
        deliver.assert_called_once_with()
        warning.assert_called_once()

    @patch(f'{COMMAND_PATH}.deliver_queued_plugin_notifications')
    @patch(f'{COMMAND_PATH}.PluginsApi')
    @patch(
        f'{COMMAND_PATH}.acquire_sync_lock',
        return_value=nullcontext(False),
    )
    def test_locked_command_does_no_work(
            self, acquire_lock, plugins_api_class, deliver):
        call_command('sync_plugins_versions')

        plugins_api_class.assert_not_called()
        deliver.assert_not_called()

    @patch(f'{COMMAND_PATH}.fcntl.flock', side_effect=BlockingIOError)
    def test_lock_contention_is_non_blocking(self, flock):
        with sync_plugins_versions.acquire_sync_lock() as acquired:
            self.assertFalse(acquired)

        flock.assert_called_once()
