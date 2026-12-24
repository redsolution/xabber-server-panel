"""Validation and synchronization of Services premium plugin entitlements."""

from datetime import datetime, timezone as datetime_timezone

import jwt

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from xabber_server_panel.api.api import EjabberdAPI, XabberServicesApi
from xabber_server_panel.base_modules.config.utils import make_xmpp_config
from xabber_server_panel.base_modules.modules.models import XServicesToken
from xabber_server_panel.base_modules.config.models import Module


PLUGIN_URI_PREFIX = 'urn:xabber:plugins:'


class PremiumEntitlementError(ValueError):
    """License data cannot be used to publish premium plugin information."""


def normalize_plugin_uri(plugin_id):
    if not isinstance(plugin_id, str) or not plugin_id:
        raise PremiumEntitlementError('Invalid plugin ID.')
    if plugin_id.startswith(PLUGIN_URI_PREFIX):
        plugin_id = plugin_id[len(PLUGIN_URI_PREFIX):]
    if not plugin_id or ':' in plugin_id:
        raise PremiumEntitlementError('Invalid plugin ID.')
    return '{}{}'.format(PLUGIN_URI_PREFIX, plugin_id)


def plugin_expiry(token, public_key, name):
    payload = jwt.decode(
        token,
        public_key,
        algorithms=['RS256'],
        issuer=settings.XABBER_SERVICES_LICENSE_ISSUER,
        options={'require': ['iss', 'iat', 'exp', 'pluginid']},
    )
    if (payload['pluginid'] != name or type(payload['exp']) is not int
            or type(payload['iat']) is not int):
        raise PremiumEntitlementError('Invalid plugin identity or expiry.')
    return datetime.fromtimestamp(payload['exp'], tz=datetime_timezone.utc)


def validate_premium_entitlements(license_key, public_key):
    """Return verified URI/JWT pairs from a Services license key.

    A malformed entitlement is ignored independently. An invalid outer license
    key invalidates the complete premium payload.
    """
    try:
        payload = jwt.decode(
            license_key,
            public_key,
            algorithms=['RS256'],
            issuer=settings.XABBER_SERVICES_LICENSE_ISSUER,
            options={'require': ['exp', 'iss', 'type']},
        )
    except (jwt.PyJWTError, TypeError, ValueError, OverflowError) as error:
        raise PremiumEntitlementError('Invalid license key.') from error

    if payload.get('type') != 'license_key':
        raise PremiumEntitlementError('Unexpected license key type.')

    entitlements = payload.get('serverEntitlements', [])
    if not isinstance(entitlements, list):
        return []

    verified = {}
    for entitlement in entitlements:
        if not isinstance(entitlement, dict) or entitlement.get('premium') is not True:
            continue
        plugins = entitlement.get('plugins', [])
        if not isinstance(plugins, list):
            continue
        for plugin in plugins:
            if not isinstance(plugin, dict):
                continue
            try:
                plugin_uri = normalize_plugin_uri(plugin.get('pluginId'))
                if plugin.get('alg') != 'RS256':
                    raise PremiumEntitlementError('Unexpected plugin JWT algorithm.')
                token = plugin.get('jwt')
                if not isinstance(token, str) or not token:
                    raise PremiumEntitlementError('Missing plugin JWT.')
                name = plugin_uri[len(PLUGIN_URI_PREFIX):]
                expiry = plugin_expiry(token, public_key, name)
                expires = plugin.get('expires')
                if type(expires) is not int or expires != expiry.timestamp():
                    continue
            except (jwt.PyJWTError, TypeError, ValueError, OverflowError, OSError):
                continue

            existing = verified.get(plugin_uri)
            if existing is None or expires > existing['expires']:
                verified[plugin_uri] = {
                    'uri': plugin_uri,
                    'jwt': token,
                    'expires': expires,
                }

    return [verified[uri] for uri in sorted(verified)]


def can_reuse_token(module, public_key, expires):
    if not module.jwt or module.expires != expires:
        return False
    try:
        return plugin_expiry(module.jwt, public_key, module.name) == expires
    except (jwt.PyJWTError, TypeError, ValueError, OverflowError, OSError):
        return False


@transaction.atomic
def reconcile_entitlements(entitlements, public_key):
    verified = {item['uri'][len(PLUGIN_URI_PREFIX):]: item for item in entitlements}
    installed = []
    candidates = Module.objects.filter(
        Q(name__in=verified) | Q(jwt__isnull=False) | Q(expires__isnull=False),
    )
    for module in candidates.select_for_update().order_by('name'):
        entry = verified.get(module.name) if not module.custom else None
        if entry is None:
            if module.jwt is not None or module.expires is not None:
                module.jwt = module.expires = None
                module.save(update_fields=['jwt', 'expires'])
            continue

        expires = datetime.fromtimestamp(entry['expires'], tz=datetime_timezone.utc)
        if not can_reuse_token(module, public_key, expires):
            module.jwt = entry['jwt']
            module.expires = expires
            module.save(update_fields=['jwt', 'expires'])
        installed.append(dict(entry, jwt=module.jwt))
    return installed


def sync_premium_entitlements():
    """Fetch, verify, and apply current premium server-info entries."""
    entitlements = []
    public_key = None
    token = XServicesToken.objects.filter(expires__gt=timezone.now()).first()

    if token:
        api = XabberServicesApi()
        response = api.license_key(data={'token': token.token})
        license_key = response.get('license_key') if isinstance(response, dict) else None
        public_key = api.license_signing_key() if license_key and not api.errors else None
        if license_key and public_key and not api.errors:
            try:
                entitlements = validate_premium_entitlements(license_key, public_key)
            except PremiumEntitlementError:
                entitlements = []

    installed = reconcile_entitlements(entitlements, public_key)
    if make_xmpp_config():
        EjabberdAPI().reload_config()
    return installed
