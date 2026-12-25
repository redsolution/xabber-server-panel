"""Validation and synchronization of Services premium package entitlements."""

from datetime import datetime, timezone as datetime_timezone

import jwt

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from xabber_server_panel.api.api import EjabberdAPI, PluginsApi, XabberServicesApi
from xabber_server_panel.base_modules.config.utils import make_xmpp_config
from xabber_server_panel.base_modules.modules.models import XServicesToken
from xabber_server_panel.base_modules.config.models import Module


PLUGIN_URI_PREFIX = 'urn:xabber:plugins:'


class PremiumEntitlementError(ValueError):
    """License data cannot be used to publish premium plugin information."""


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

    services = payload.get('services')
    if not isinstance(services, list):
        return []
    packages = {
        row['serviceId']: row['expires'] for row in services
        if isinstance(row, dict) and row.get('type') == 'pocket'
        and isinstance(row.get('serviceId'), str)
        and type(row.get('expires')) in (int, float)
        and type(row.get('quantity')) is int and row['quantity'] > 0
    }

    verified = {}
    for entitlement in entitlements:
        if not isinstance(entitlement, dict) or entitlement.get('premium') is not True:
            continue
        name = entitlement.get('productId')
        if not isinstance(name, str) or not name or ':' in name or name not in packages:
            continue
        token = entitlement.get('jwt')
        if entitlement.get('alg') != 'RS256' or not isinstance(token, str) or not token:
            continue
        try:
            expiry = plugin_expiry(token, public_key, name)
        except (jwt.PyJWTError, TypeError, ValueError, OverflowError, OSError):
            continue
        expires = entitlement.get('expires')
        if type(expires) is not int or expires != expiry.timestamp() or expires > packages[name]:
            continue
        uri = PLUGIN_URI_PREFIX + name
        if uri not in verified or expires > verified[uri]['expires']:
            verified[uri] = {'uri': uri, 'jwt': token, 'expires': expires}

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
        entry = verified.get(module.name)
        if (module.custom or module.track != 'paid' or not module.refresh_token
                or (entry and entry['installation'] != module.refresh_token)):
            entry = None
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
        if entry['renewed'] != module.refresh_token:
            module.refresh_token = entry['renewed']
            module.save(update_fields=['refresh_token'])
        installed.append({'uri': entry['uri'], 'jwt': module.jwt, 'expires': entry['expires']})
    return installed


def check_installations(entries, license_key):
    """Only publish a paid package while its own seat is confirmed."""
    rights = {entry['uri'][len(PLUGIN_URI_PREFIX):]: entry for entry in entries}
    candidates = Module.objects.filter(
        name__in=rights, custom=False, track='paid',
    ).exclude(refresh_token=None).exclude(refresh_token='')
    verified = []
    for module in candidates:
        result = PluginsApi().check_installation(module.name, module.refresh_token, license_key)
        if not isinstance(result, dict) or result.get('active') is not True:
            continue
        token = result.get('refresh_token')
        if isinstance(token, str) and token:
            verified.append(dict(rights[module.name], installation=module.refresh_token, renewed=token))
    return verified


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
                entries = validate_premium_entitlements(license_key, public_key)
                entitlements = check_installations(entries, license_key)
            except PremiumEntitlementError:
                entitlements = []

    installed = reconcile_entitlements(entitlements, public_key)
    if make_xmpp_config():
        EjabberdAPI().reload_config()
    return installed
