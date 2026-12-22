"""Validation and synchronization of Services premium plugin entitlements."""

import jwt

from django.conf import settings
from django.utils import timezone

from xabber_server_panel.api.api import XabberServicesApi
from xabber_server_panel.base_modules.config.utils import make_xmpp_config
from xabber_server_panel.base_modules.modules.models import XServicesToken
from xabber_server_panel.utils import reload_server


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
    except jwt.PyJWTError as error:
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
                nested_payload = jwt.decode(
                    token,
                    public_key,
                    algorithms=['RS256'],
                    issuer=settings.XABBER_SERVICES_LICENSE_ISSUER,
                    options={'require': ['iss', 'iat', 'exp', 'pluginid']},
                )
                if normalize_plugin_uri(nested_payload.get('pluginid')) != plugin_uri:
                    raise PremiumEntitlementError('Plugin JWT does not match entitlement.')
            except (PremiumEntitlementError, jwt.PyJWTError):
                continue

            existing = verified.get(plugin_uri)
            if existing is None or nested_payload['exp'] > existing['expires']:
                verified[plugin_uri] = {
                    'uri': plugin_uri,
                    'jwt': token,
                    'expires': nested_payload['exp'],
                }

    return [verified[uri] for uri in sorted(verified)]


def sync_premium_entitlements():
    """Fetch, verify, and apply current premium comments; fail closed."""
    entitlements = []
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

    make_xmpp_config(premium_entitlements=entitlements)
    reload_server()
    return entitlements
