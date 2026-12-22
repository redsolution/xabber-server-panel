import logging
import subprocess

from django.conf import settings
from django.utils import timezone

from xabber_server_panel.base_modules.config.models import Module
from xabber_server_panel.base_modules.modules.models import (
    PluginReleaseNotification,
)


DELIVERY_TIMEOUT_SECONDS = 10
MAX_DELIVERY_ATTEMPTS = 5
MESSAGE_SUBJECT = 'Plugin update available'

logger = logging.getLogger('django')


def build_plugin_update_message(notification):
    module = Module.objects.filter(name=notification.plugin_name).first()
    if module is None:
        raise ValueError('Installed module not found.')

    display_name = module.verbose_name or module.name
    body = (
        f'{display_name} has a new compatible release.\n\n'
        f'Installed: {module.version} ({module.track})\n'
        f'Available: {notification.version} ({notification.track})\n\n'
        'Open Xabber Server Panel -> Modules to review and install the update.'
    )
    return MESSAGE_SUBJECT, body


def get_notification_sender(recipient_jid):
    try:
        localpart, domain = recipient_jid.rsplit('@', 1)
    except (AttributeError, ValueError):
        raise ValueError('Recipient JID is invalid.')

    if not localpart or not domain:
        raise ValueError('Recipient JID is invalid.')
    return domain


def send_plugin_release_notification(notification):
    if notification.attempts >= MAX_DELIVERY_ATTEMPTS:
        return False

    try:
        sender = get_notification_sender(notification.recipient_jid)
        subject, body = build_plugin_update_message(notification)
        result = subprocess.run(
            [
                settings.XMPP_SERVER_CTL,
                'send_message',
                'chat',
                sender,
                notification.recipient_jid,
                subject,
                body,
            ],
            capture_output=True,
            text=True,
            timeout=DELIVERY_TIMEOUT_SECONDS,
            check=False,
        )
        if result.returncode != 0:
            error = (
                (result.stderr or '').strip()
                or f'ejabberdctl exited with code {result.returncode}.'
            )
            return _mark_delivery_failed(
                notification,
                error,
                exit_code=result.returncode,
            )
    except subprocess.TimeoutExpired:
        return _mark_delivery_failed(
            notification,
            f'Command timed out after {DELIVERY_TIMEOUT_SECONDS} seconds.',
        )
    except (OSError, ValueError) as error:
        return _mark_delivery_failed(notification, str(error))

    notification.status = PluginReleaseNotification.STATUS_SENT
    notification.sent_at = timezone.now()
    notification.last_error = ''
    notification.save(update_fields=['status', 'sent_at', 'last_error'])
    return True


def deliver_queued_plugin_notifications():
    notifications = PluginReleaseNotification.objects.filter(
        status__in=(
            PluginReleaseNotification.STATUS_PENDING,
            PluginReleaseNotification.STATUS_FAILED,
        ),
        attempts__lt=MAX_DELIVERY_ATTEMPTS,
    ).order_by('created', 'id')

    sent = 0
    failed = 0
    for notification in notifications:
        if send_plugin_release_notification(notification):
            sent += 1
        else:
            failed += 1

    return {
        'sent': sent,
        'failed': failed,
    }


def _mark_delivery_failed(notification, error, exit_code=None):
    notification.attempts += 1
    notification.status = PluginReleaseNotification.STATUS_FAILED
    notification.last_error = (error or 'Unknown delivery error.')[:2000]
    notification.save(update_fields=['attempts', 'status', 'last_error'])

    log = logger.error if notification.attempts >= MAX_DELIVERY_ATTEMPTS else logger.warning
    log(
        'Plugin notification delivery failed: '
        'plugin_name=%s version=%s track=%s recipient_jid=%s '
        'attempt=%s exit_code=%s error=%s',
        notification.plugin_name,
        notification.version,
        notification.track,
        notification.recipient_jid,
        notification.attempts,
        exit_code,
        notification.last_error,
    )
    return False
