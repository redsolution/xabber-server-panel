import requests

from django.conf import settings
from django.contrib import messages

from xabber_server_panel.custom_auth.exceptions import UnauthorizedException
from xabber_server_panel.utils import get_error_messages, is_ejabberd_started, get_xmpp_version
from xabber_server_panel import version as xabber_server_panel_version
from xabber_server_panel.base_modules.config.utils import parse_available_modules, process_purchased_modules


class BaseAPI:
    def __init__(self, base_url, request=None, token_prefix='Bearer'):
        self.token = None
        self.session = requests.Session()
        self.base_url = base_url
        self.raw_response = None
        self.response = {}
        self.errors = []
        self.request = request
        self.token_prefix = token_prefix

    def fetch_token(self, token):
        self.token = token
        self.session.headers.update({'Authorization': f'{self.token_prefix} {token}'})

    def _wrapped_call(self, method, url, data, http_method, stream=False):
        try:
            if http_method in ("post", "delete", "put"):
                self.raw_response = method(url, json=data, timeout=settings.HTTP_REQUEST_TIMEOUT, stream=stream)
            elif http_method == "get":
                self.raw_response = method(url, params=data, timeout=settings.HTTP_REQUEST_TIMEOUT, stream=stream)
        except requests.exceptions.ConnectionError:
            self._add_error('Connection error.')
        except requests.exceptions.RequestException as e:
            self._add_error(f'Request error: {e}')
        except Exception as e:
            self._add_error(str(e))

    def _call_method(self, http_method, relative_url, data=None, stream=False):
        method = getattr(self.session, http_method)
        url = self.base_url + relative_url
        self._wrapped_call(method, url, data or {}, http_method, stream)
        self._parse_response()
        self._create_error_messages()

        # if settings.DEBUG:
        #     print('request:', http_method, url, data)
        #     print('raw response:', self.raw_response)
        #     print('response:', self.response)
        #     print('errors:', self.errors)

    def _parse_response(self):
        self.response = self.raw_response
        
        if self.raw_response is not None:
            if self.raw_response.ok:
                content_type = self.raw_response.headers.get('content-type', '')
                if 'application/json' in content_type:
                    try:
                        self.response = self.raw_response.json()
                    except Exception:
                        self._add_error('invalid_json_response')
            else:
                if self.raw_response.reason not in self.errors:
                    self.errors.append(self.raw_response.reason)

    def _create_error_messages(self):
        if self.errors and self.request:
            error_messages = get_error_messages(self.request)
            for error in self.errors:
                if error not in error_messages:
                    messages.error(self.request, error)

    def _add_error(self, message):
        if message not in self.errors:
            self.errors.append(message)


class EjabberdAPI(BaseAPI):

    def __init__(self, request=None):
        super().__init__(base_url=settings.XMPP_SERVER_API_URL, request=request, token_prefix='Bearer')

    def _call_method(self, http_method, relative_url, data=None):
        if is_ejabberd_started():
            super()._call_method(http_method, relative_url, data)
        else:
            self._add_error('Ejabberd is not started')
        
        try:
            self.response['errors'] = self.errors
        except:
            pass

    def _parse_response(self):

        """ Jsonify response or add errors if response is not ok """

        if self.raw_response and self.raw_response.ok:
            try:
                json_raw_response = self.raw_response.json()
                if isinstance(json_raw_response, dict):
                    self.response = json_raw_response
            except Exception:
                self.errors += ['invalid_json_response']
        else:
            # logout if user unauthorized
            if self.raw_response.status_code in [401, 403] and self.request:
                raise UnauthorizedException

            if self.raw_response.reason not in self.errors:
                self.errors += [self.raw_response.reason]

    def login(self, credentials):
        """
            Args: username, password
        """

        username = credentials.get('username')
        password = credentials.get('password')

        # set auth header
        self.session.auth = requests.auth.HTTPBasicAuth(username, password)

        self._call_method('post', '/issue_token', data={})

        # fetch token if success
        if not self.errors:
            token = self.response.get('token')
            self.fetch_token(token)

            if self.request:
                # set token in session
                # self.request.session.flush()
                self.request.session['api_token'] = token
                self.request.session.modified = True

        return self.response

    def logout(self, host):
        data = {
            "token": self.token,
            "host": host
        }
        self._call_method('post', '/revoke_token', data=data)
        return self.response

    def get_vhosts(self, data={}):

        """ Get Virtual host list """

        self._call_method('get', '/vhosts', data=data)
        return self.response

    def set_admin(self, data):

        """
            Args: username, host
        """

        self._call_method('post', '/admins', data=data)
        return self.response

    def del_admin(self, data):

        """
            Args: username, host
        """

        self._call_method('delete', '/admins', data=data)
        return self.response

    def set_permissions(self, data):
        """
            Example:
                {
                    "username": "username",
                    "host": "example.com",
                    "permissions": {
                        "circles": "write",
                        "users": "read"
                    },
                }
        """
        self._call_method('post', '/permissions', data=data)
        return self.response

    def get_users(self, data):
        """
            Args: host
        """

        self._call_method('get', '/users', data=data)
        return self.response

    def get_users_count(self, data):
        """
            Args: host
        """

        self._call_method('get', '/users/count', data=data)
        return self.response

    def get_groups(self, data):
        """
            Args: host
        """
        self._call_method('get', '/groups', data=data)
        return self.response

    def get_groups_count(self, data):
        """
            Args: host
        """

        self._call_method('get', '/groups/count', data=data)
        return self.response

    def create_user(self, data):
        """
            Example:
                data = {
                    'username': "username",
                    'host': "host",
                    'nickname': "nickname",
                    'first_name': "first_name",
                    'last_name': "last_name",
                    'is_admin': True,
                    'expires': date,
                    'vcard': {
                        'nickname': "nickname",
                        'n': {
                            'given': "first_name",
                            'family': "last_name"
                        },
                        'photo': {'type': '', 'binval': ''}
                    }
                }
        """

        self.register_user(data)
        self.set_vcard(data)

        return self.response

    def register_user(self, data):

        user_data = {
            "username": data.get("username", ''),
            "host": data.get("host", ''),
            "password": data.get("password", '')
        }

        self._call_method('post', '/users', data=user_data)
        return self.response

    def unregister_user(self, data):
        """
            Args: username, host
        """

        self._call_method('delete', '/users', data=data)
        return self.response

    def set_vcard(self, data):

        vcard_data = {
            "username": data.get("username"),
            "host": data.get("host"),
            "vcard": data.get('vcard', {})
        }
        self._call_method('post', '/vcard', data=vcard_data)
        return self.response

    def get_vcard(self, data):
        """
            Args: username, host
        """

        self._call_method('get', '/vcard', data=data)
        return self.response

    def change_password_api(self, data):

        """
            Args: password, username, host
        """

        self._call_method('put', '/users/set_password', data=data)
        return self.response

    def get_circles(self, data):
        """
            Args: host
        """

        self._call_method('get', '/circles', data=data)
        return self.response

    def get_circles_info(self, data):
        """
            Args: circle, host
        """

        self._call_method('get', '/circles/info', data=data)
        return self.response

    def create_circle(self, data):

        """
            Create/update circle
            Example:
                {
                    'circle': 'circle.circle',
                    'host': 'circle.host',
                    'name': 'circle.name',
                    'description': 'circle.description',
                    'displayed_groups': [],
                    'all_users': False
                }

        """

        self._call_method('post', '/circles', data=data, )
        return self.response

    def delete_circle(self, data):
        """
            Args: circle, host
        """
        self._call_method('delete', '/circles', data=data)
        return self.response

    def create_group(self, data):
        """
            Example:
                {
                    "localpart": "name",
                    "host": "example.com",
                    "owner": "name@example.com",
                    "name": "group name",
                    "privacy": "public/incognito",
                    "index": "none/local/global",
                    "membership": "open/member-only"
                }
        """

        self._call_method('post', '/groups', data=data)
        return self.response

    def delete_group(self, data):

        """
            Example:
                {
                    "localpart": "name",
                    "host": "example.com"
                }
        """

        self._call_method('delete', '/groups', data=data)
        return self.response

    def add_circle_members(self, data):

        """
            Example:
                {
                    'circle': circle.circle,
                    'host': circle.host,
                    'grouphost': circle.host, [optional]
                    'members': ['@all@']
                }
        """
        self._call_method('post', '/circles/members', data=data)
        return self.response

    def get_circle_members(self, data):
        """
            Args: circle, host
        """
        self._call_method('get', '/circles/members', data=data)
        return self.response

    def del_circle_members(self, data):

        """
            Example:
                {
                    'circle': circle.circle,
                    'host': circle.host,
                    'grouphost': circle.host, [optional]
                    'members': ['@all@']
                }
        """
        self._call_method('delete', '/circles/members', data=data)
        return self.response

    def stats_host(self, data):
        """
            Args: host
        """

        self._call_method('get', '/users/online', data=data)
        return self.response

    def get_keys(self, data):
        """
            Args: host
        """

        self._call_method('get', '/registration/keys', data=data)
        return self.response

    def create_key(self, data):
        """
            Args: host, expire[, description]
        """

        self._call_method('post', '/registration/keys', data=data)
        return self.response

    def change_key(self, data, key):
        """
            Args: host, expire[, description]
        """

        self._call_method('put', '/registration/keys/{}'.format(key), data=data)
        return self.response

    def delete_key(self, data, key):
        """
            Args: host
        """
        self._call_method('delete', '/registration/keys/{}'.format(key), data=data)
        return self.response

    def block_user(self, data):
        """
            Args: host, username, reason
        """

        self._call_method('post', '/users/block', data=data)
        return self.response

    def unblock_user(self, data):
        """
            Args: host, username
        """

        self._call_method('delete', '/users/block', data=data)
        return self.response

    def ban_user(self, data):
        """
            Args: host, username
        """

        self._call_method('post', '/users/ban', data=data)
        return self.response

    def unban_user(self, data):
        """
            Args: host, username
        """

        self._call_method('delete', '/users/ban', data=data)
        return self.response

    def reload_config(self):
        """
            Args: none
        """

        self._call_method('post', '/config/reload', data=None)
        return self.response


class PluginsApi(BaseAPI):

    def __init__(self, request=None):
        super().__init__(base_url=settings.PLUGINS_API_URL, request=request, token_prefix='Token')

    def _wrapped_call(self, method, url, data, http_method, stream=False):
        try:
            if http_method in ("post", "delete", "put"):
                self.raw_response = method(url, data=data, timeout=settings.HTTP_REQUEST_TIMEOUT, stream=stream)
            elif http_method == "get":
                self.raw_response = method(url, params=data, timeout=settings.HTTP_REQUEST_TIMEOUT, stream=stream)
        except requests.exceptions.ConnectionError:
            self._add_error('Connection error.')
        except requests.exceptions.RequestException as e:
            self._add_error(f'Request error: {e}')
        except Exception as e:
            self._add_error(str(e))

    # disable error messages
    def _create_error_messages(self):
        pass

    def get_plugins(self, data=None):

        url = '/plugins/'
        params = dict(data or {})
        params.setdefault('verified', 'true')
        params['xabber_server_panel_version'] = xabber_server_panel_version

        xmpp_server_version = get_xmpp_version()
        if xmpp_server_version:
            params['xmpp_server_version'] = xmpp_server_version.strip()

        self._call_method('get', url, params)

        if self.errors:
            return {}

        try:
            return parse_available_modules(self.response.content)
        except Exception:
            self._add_error('Invalid plugins response.')
            return {}

    def get_purchased_plugins(self, key):
        url = '/plugins/purchased/'

        data = {
            "key": key
        }

        self._call_method('post', url, data)

        if not self.errors:
            purchased_modules = process_purchased_modules(self.response)
        else:
            purchased_modules = []

        return purchased_modules

    def get_access_token(self, release_id, data):
        """
            Args: key
        """

        url = '/token/%s/' % release_id

        self._call_method('post', url, data=data)
        return self.response

    def refresh_token(self, release_id, data):
        """
            Args: key
        """

        url = '/token/refresh/%s/' % release_id

        self._call_method('post', url, data=data)
        return self.response

    def check_installation(self, name, refresh_token, license_key, confirm=False):
        self._call_method('post', '/token/check/', data={
            'name': name,
            'key': refresh_token,
            'license_key': license_key,
            'confirm': '1' if confirm else '0',
        })
        return self.response

    def delete_refresh_token(self):
        """
            Args: key
        """

        url = '/token/delete/'

        self._call_method('get', url, data={})
        return self.response

    def download_release(self, release_id):

        url = '/download/%s/' % release_id

        self._call_method('get', url, {}, stream=True)
        return self.response
    

class XabberServicesApi(BaseAPI):

    def __init__(self, request=None):
        super().__init__(base_url=settings.XABBER_SERVICES_API_URL, request=request)

    # disable error messages
    def _create_error_messages(self):
        pass

    def code_request(self, jid, type='message'):
        url = '/xmpp_auth/code_request/'

        data = {
            "jid": jid,
            "type": type
        }

        self._call_method('post', url, data)
        return self.response
    
    def license_token(self, jid, code):
        url = '/api/v1/accounts/license-token/'

        data = {
            "jid": jid,
            "code": code
        }

        self._call_method('post', url, data)
        return self.response
    
    def license_key(self, data={}):
        url = '/api/v1/accounts/license-key/'

        self._call_method('post', url, data)
        return self.response

    def license_signing_key(self):
        url = (
            settings.XABBER_SERVICES_LICENSE_SIGNING_KEY_URL
            or '{}{}'.format(self.base_url, '/api/v1/license-signing-key/')
        )

        try:
            self.raw_response = self.session.get(
                url,
                timeout=settings.HTTP_REQUEST_TIMEOUT,
            )
        except requests.exceptions.ConnectionError:
            self._add_error('Connection error.')
        except requests.exceptions.RequestException as error:
            self._add_error('Request error: {}'.format(error))
        self._parse_response()
        self._create_error_messages()
        if self.errors or self.raw_response is None:
            return None
        return self.raw_response.text
    
    def product_list(self, data={}):
        url = '/api/v1/accounts/products/'

        self._call_method('get', url, data)
        return self.response
