import fcntl
import logging
import os
import tempfile
from contextlib import contextmanager

from django.core.management.base import BaseCommand

from xabber_server_panel.api.api import PluginsApi
from xabber_server_panel.base_modules.modules.notifications import (
    deliver_queued_plugin_notifications,
)
from xabber_server_panel.base_modules.modules.utils import (
    get_installed_module_updates,
    queue_plugin_update_notifications,
)


LOCK_FILE_NAME = 'xabber-server-panel-sync-plugins-versions.lock'
logger = logging.getLogger('django')


@contextmanager
def acquire_sync_lock():
    lock_path = os.path.join(tempfile.gettempdir(), LOCK_FILE_NAME)
    with open(lock_path, 'a+') as lock_file:
        try:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return

        try:
            yield True
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


class Command(BaseCommand):
    help = 'Discover compatible plugin updates and deliver administrator notifications.'

    def handle(self, *args, **options):
        with acquire_sync_lock() as acquired:
            if not acquired:
                return

            self._discover_updates()
            deliver_queued_plugin_notifications()

    @staticmethod
    def _discover_updates():
        try:
            plugins_api = PluginsApi()
            available_modules = plugins_api.get_plugins()
            if plugins_api.errors:
                logger.warning(
                    'Plugin release discovery failed: error=%s',
                    '; '.join(str(error) for error in plugins_api.errors)[:2000],
                )
                return

            updates = get_installed_module_updates(available_modules)
            queue_plugin_update_notifications(updates)
        except Exception as error:
            logger.warning(
                'Plugin release discovery failed: error=%s',
                str(error)[:2000],
            )
