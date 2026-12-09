"""FOFA-compatible API tools and CLI. One API request per tool invocation."""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import logging
import os
from pathlib import Path
import re
import sys
from typing import Any
from urllib.parse import quote

import httpx
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

load_dotenv(Path(__file__).with_name('.env'), override=False)
mcp = FastMCP('fofasearch')
# httpx INFO logs include the credential-bearing URL.
logging.getLogger('httpx').setLevel(logging.WARNING)
logging.getLogger('httpcore').setLevel(logging.WARNING)
FOFA_API_BASE = os.getenv('FOFA_API_BASE', 'https://fofoapi.com').strip().rstrip('/')
# Route supported APIs from the configured origin or search endpoint.
API_ROOT = FOFA_API_BASE.removesuffix('/api/v1/search/all')
_stopped: set[str] = set()


def _accounts() -> list[tuple[str, str, str]]:
    accounts = []
    for label, suffix in [('primary', ''), ('backup', '_BACKUP'), ('backup2', '_BACKUP2')]:
        key = (os.getenv('FOFA_KEY' + suffix) or os.getenv('FOFA_API_KEY' + suffix) or '').strip()
        if key:
            accounts.append((label, os.getenv('FOFA_EMAIL' + suffix, '').strip(), key))
    return accounts


def _redact(value: Any) -> Any:
    if isinstance(value, str):
        for _, _, key in _accounts():
            value = value.replace(key, '[REDACTED]')
        return value
    if isinstance(value, dict):
        return {k: _redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(v) for v in value]
    return value


async def _request(path: str, params: dict[str, Any], account: str) -> dict[str, Any]:
    selected = next((a for a in _accounts() if a[0] == account), None)
    if not selected:
        return {'error': True, 'message': 'Account not configured', 'account_used': account}
    if account in _stopped and path != '/api/v1/info/my':
        return {'error': True, 'message': 'Account stopped after quota exhaustion; check info/my before restarting the server.', 'account_used': account}
    _, email, key = selected
    params = {**params, 'key': key}
    if email:
        params['email'] = email
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
            response = await client.get(API_ROOT + path, params=params, headers={'User-Agent': 'fofa-mcp/2.0', 'Accept': 'application/json'})
        try:
            data = response.json()
        except ValueError:
            data = {'error': True, 'message': 'Provider returned non-JSON response'}
        if not isinstance(data, dict):
            data = {'error': True, 'message': 'Provider returned non-object JSON'}
        if response.status_code >= 300:
            data['error'] = True
        data['http_status'] = response.status_code
        data['account_used'] = account
        message = str(data.get('errmsg') or data.get('message') or '')
        if '已用完' in message or '820041' in message:
            _stopped.add(account)
            data['error'] = True
            data['quota_exhausted'] = True
        return _redact(data)
    except httpx.HTTPError as exc:
        # Exception strings may contain the credential-bearing request URL.
        return {'error': True, 'message': type(exc).__name__, 'account_used': account}


def _query(query: str) -> str:
    if not query.strip():
        raise ValueError('A non-empty query is required')
    # Ignore quoted values when checking operators, e.g. body="after=...".
    syntax = re.sub(r'"(?:\\.|[^"\\])*"', '""', query)
    if '*=' in syntax:
        raise ValueError('This provider does not support *=')
    if re.search(r'\bafter\s*=', syntax) and re.search(r'\bbefore\s*=', syntax):
        raise ValueError('This provider supports after or before, not both together')
    return base64.b64encode(query.encode('utf-8')).decode('ascii')


def _search_params(query: str, fields: str, size: int, full: bool) -> dict[str, Any]:
    names = [name.strip() for name in fields.split(',')]
    if not all(names):
        raise ValueError('fields must contain non-empty comma-separated field names')
    limit = 2000 if {'header', 'banner', 'cert'}.intersection(names) else 10000
    if not 1 <= size <= limit:
        raise ValueError(f'size must be between 1 and {limit} for these fields')
    return {'qbase64': _query(query), 'fields': ','.join(names), 'size': size, 'full': str(full).lower()}


def _rows(data: dict[str, Any], fields: str, query: str) -> dict[str, Any]:
    # Preserve provider results and total/consumption metadata without renaming.
    data['requested_fields'] = fields.split(',')
    data['query'] = query
    if isinstance(data.get('results'), list):
        data['count'] = len(data['results'])
    return data


_DEFAULT_SEARCH_SIZE = 1000


@mcp.tool()
async def get_alerts(domain: str = '', ip: str = '', port: str = '', host: str = '',
                     body: str = '', icon_hash: str = '', icp: str = '', status_code: str = '',
                     query: str = '', fields: str = 'host,ip,port', size: int = _DEFAULT_SEARCH_SIZE,
                     page: int = 1, full: bool = False, account: str = 'primary') -> dict[str, Any]:
    """Search FOFA assets using query or structured filters, not both.

    fields is comma-separated (default host,ip,port). No implicit status_code filter.
    One page per call: page=1, size=1000; page*size <= 10000.
    With header, banner or cert, size <= 2000. Quota is charged per returned row.
    """
    filters = {k: v for k, v in {'domain': domain, 'ip': ip, 'port': port, 'host': host,
               'body': body, 'icon_hash': icon_hash, 'icp': icp, 'status_code': status_code}.items() if v}
    if query and filters:
        raise ValueError('Use query OR structured filters')
    if not query:
        query = ' && '.join(f'{k}={json.dumps(v, ensure_ascii=False)}' for k, v in filters.items())
    params = _search_params(query, fields, size, full)
    if page < 1 or page * size > 10000:
        raise ValueError('page must be positive and page*size must not exceed 10000')
    params['page'] = page
    return _rows(await _request('/api/v1/search/all', params, account), params['fields'], query)


@mcp.tool()
async def search_stats(query: str, fields: str = '', size: int = 5,
                       account: str = 'primary') -> dict[str, Any]:
    """Aggregate FOFA results. fields is comma-separated; size is buckets per dimension.

    Costs 1000 quota per call.
    """
    if size < 1:
        raise ValueError('size must be positive')
    return await _request('/api/v1/search/stats', {'qbase64': _query(query), 'fields': fields, 'size': size}, account)


@mcp.tool()
async def search_host(host: str, detail: bool = False, account: str = 'primary') -> dict[str, Any]:
    """Look up an IP or domain, not a URL. Set detail=true for more data. Costs 1000 quota."""
    if not host.strip() or any(c in host for c in '/?#@') or any(c.isspace() for c in host):
        raise ValueError('host must be an IP or domain, not a URL')
    return await _request('/api/v1/host/' + quote(host, safe=''), {'detail': str(detail).lower()}, account)


@mcp.tool()
async def get_user_info(account: str = 'primary') -> dict[str, Any]:
    """Read /info/my: actual remaining quota and expiry, as returned by provider. No query quota cost."""
    return await _request('/api/v1/info/my', {}, account)


def main() -> None:
    mcp.run(transport='stdio')


def _cli() -> None:
    parser = argparse.ArgumentParser(description='FOFA APIs; stats/host each cost 1000 quota')
    parser.add_argument('--action', choices=['search', 'stats', 'host', 'info'], default='search')
    for name in ['domain', 'ip', 'port', 'host', 'body', 'icon_hash', 'icp', 'status_code', 'query']:
        parser.add_argument('--' + name, default='')
    parser.add_argument('--fields', default=None)
    parser.add_argument('--size', type=int, default=None)
    parser.add_argument('--page', type=int, default=1)
    parser.add_argument('--full', action='store_true')
    parser.add_argument('--detail', action='store_true')
    parser.add_argument('--account', choices=['primary', 'backup', 'backup2'], default='primary')
    args = vars(parser.parse_args())
    action = args.pop('action')
    account = args['account']
    fields = args['fields'] if args['fields'] is not None else ('' if action == 'stats' else 'host,ip,port')
    size = args['size'] if args['size'] is not None else (5 if action == 'stats' else _DEFAULT_SEARCH_SIZE)
    async def run():
        if action == 'info':
            return await get_user_info(account)
        if action == 'host':
            return await search_host(args['host'], args['detail'], account)
        if action == 'stats':
            return await search_stats(args['query'], fields, size, account)
        args.pop('detail')
        args.update(fields=fields, size=size)
        return await get_alerts(**args)
    try:
        result = asyncio.run(run())
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result.get('error'):
        sys.exit(1)


if __name__ == '__main__':
    _cli() if len(sys.argv) > 1 else main()
