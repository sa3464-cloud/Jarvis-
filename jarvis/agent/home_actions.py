"""Explicit Home Assistant actions for configured lights and switches."""
import ipaddress
import json
import re
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from . import voice


ENTITY = re.compile(r'(light|switch)\.[a-z0-9_]{1,127}')
LAN_NETWORKS = tuple(ipaddress.ip_network(network) for network in (
    '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', 'fc00::/7',
))
MAX_RESPONSE = 1024 * 1024


def _home_url(value):
    message = 'Use a Home Assistant HTTPS origin or an HTTP origin with a private LAN IP address.'
    if re.search(r'[\s\\?#\x00-\x1f\x7f]', value):
        raise ValueError(message)
    try:
        parts = urlsplit(value)
        host, port = parts.hostname, parts.port
    except ValueError:
        raise ValueError(message) from None
    if (parts.scheme not in ('https', 'http') or not host or port == 0
            or parts.username is not None or parts.password is not None
            or parts.path not in ('', '/') or not re.fullmatch(r'[a-zA-Z0-9.:\[\]-]+', parts.netloc)):
        raise ValueError(message)
    if parts.scheme == 'http':
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            raise ValueError(message) from None
        if not any(address in network for network in LAN_NETWORKS):
            raise ValueError(message)
    authority = f'[{host}]' if ':' in host else host
    return f'{parts.scheme}://{authority}' + (f':{port}' if port is not None else '')


def _request(origin, path, token, payload=None):
    data = json.dumps(payload).encode('utf-8') if payload is not None else None
    headers = {'Authorization': f'Bearer {token}', 'Accept': 'application/json'}
    if data is not None:
        headers['Content-Type'] = 'application/json'
    request = Request(origin + path, data=data, headers=headers)
    try:
        with build_opener(ProxyHandler({}), voice.NoRedirect()).open(request, timeout=8) as response:
            body = response.read(MAX_RESPONSE + 1)
        if len(body) > MAX_RESPONSE:
            raise RuntimeError('Home Assistant returned too much data.')
        return json.loads(body)
    except HTTPError as error:
        code = error.code
        error.close()
        if code in (401, 403):
            raise RuntimeError('Home Assistant denied access. Check its token and permissions.') from None
        raise RuntimeError(f'Home Assistant returned HTTP {code}.') from None
    except (URLError, OSError, HTTPException):
        raise RuntimeError('Jarvis could not reach Home Assistant.') from None
    except ValueError:
        raise RuntimeError('Home Assistant returned an invalid response.') from None


def run(args):
    """Read or control one explicitly configured light or switch."""
    if len(args) != 2 or args[0] not in ('status', 'on', 'off'):
        raise ValueError('Use /home status, /home on, or /home off with one light or switch entity ID.')
    action, entity_id = args
    entity = ENTITY.fullmatch(entity_id)
    if not entity:
        raise ValueError('Use a light or switch entity ID such as light.desk.')

    config = voice.settings()
    url = config.get('JARVIS_HOME_URL', '').strip()
    token = config.get('JARVIS_HOME_TOKEN', '').strip()
    allowed = re.split(r'[,\s]+', config.get('JARVIS_HOME_ENTITIES', '').strip())
    if not url or not token or not any(allowed):
        raise RuntimeError('Configure JARVIS_HOME_URL, JARVIS_HOME_TOKEN, and JARVIS_HOME_ENTITIES in jarvis/.env.')
    if entity_id not in allowed:
        raise ValueError('Add this entity to JARVIS_HOME_ENTITIES before using it.')
    if not re.fullmatch(r'[A-Za-z0-9._~+/=-]{1,4096}', token):
        raise RuntimeError('Check the Home Assistant token in jarvis/.env.')
    origin = _home_url(url)

    if action == 'status':
        result = _request(origin, f'/api/states/{entity_id}', token)
        state = result.get('state') if isinstance(result, dict) and result.get('entity_id') == entity_id else None
        if state not in ('on', 'off', 'unavailable', 'unknown'):
            raise RuntimeError('Home Assistant returned an unexpected device state.')
        return f'Home Assistant reports {entity_id} is {state}.'

    result = _request(origin, f'/api/services/{entity[1]}/turn_{action}', token, {'entity_id': entity_id})
    if not isinstance(result, list):
        raise RuntimeError('Home Assistant did not confirm that it accepted the command.')
    return f'Home Assistant accepted the command to turn {entity_id} {action}.'
