"""Local helper for the authorized disposable VM pilot. Never prints credentials."""
import argparse
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / '.local'
TF = ROOT / 'terraform' / 'smoke-vm'

def credentials():
    path = LOCAL / 'cloudstack.credentials.xml'
    if not path.is_file():
        raise RuntimeError('Run scripts/Set-CloudCredentials.ps1 first.')
    quoted = str(path).replace("'", "''")
    ps = "$c=Import-Clixml -LiteralPath '" + quoted + "'; " + (
        "[pscustomobject]@{url=$c.ApiUrl;"
        "key=([System.Net.NetworkCredential]::new('', $c.ApiKey)).Password;"
        "secret=([System.Net.NetworkCredential]::new('', $c.SecretKey)).Password}"
        "|ConvertTo-Json -Compress"
    )
    encoded = base64.b64encode(ps.encode('utf-16le')).decode()
    proc = subprocess.run(
        ['powershell', '-NoProfile', '-EncodedCommand', encoded],
        capture_output=True, text=True, encoding='utf-8', errors='replace'
    )
    if proc.returncode:
        raise RuntimeError('Windows encrypted credentials could not be read.')
    value = json.loads(proc.stdout.lstrip('\ufeff'))
    if not value.get('key') or not value.get('secret'):
        raise RuntimeError('Credential values are empty.')
    if value['url'] != 'https://dku.kloud.zone/client/api':
        raise RuntimeError('Unexpected API endpoint; review before sending keys.')
    return value

def redact(text, creds):
    for value in [creds['key'], creds['secret']]:
        text = text.replace(value, '[REDACTED]')
        text = text.replace(urllib.parse.quote(value, safe=''), '[REDACTED]')
    return re.sub(r'(?i)([?&](?:apikey|signature)=)[^&\s]+', r'\1[REDACTED]', text)

def api(creds, command, **fields):
    if not command.startswith('list'):
        raise RuntimeError('This helper only allows read-only list API calls.')
    return _request(creds, command, **fields)


def _request(creds, command, **fields):
    params = {'command': command, 'response': 'json', 'apikey': creds['key']}
    params.update({key: str(value) for key, value in fields.items()})
    canonical = '&'.join(
        key + '=' + urllib.parse.quote(value, safe='')
        for key, value in sorted(params.items())
    ).lower()
    params['signature'] = base64.b64encode(
        hmac.new(creds['secret'].encode(), canonical.encode(), hashlib.sha1).digest()
    ).decode()
    request = urllib.request.Request(
        creds['url'], data=urllib.parse.urlencode(params).encode(),
        headers={'Accept': 'application/json'}
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            obj = json.load(response)
    except urllib.error.HTTPError as error:
        raise RuntimeError('CloudStack HTTP error ' + str(error.code)) from None
    payload = obj.get(command.lower() + 'response', obj.get('errorresponse'))
    if not isinstance(payload, dict):
        raise RuntimeError('Unexpected CloudStack response.')
    if 'errorcode' in payload:
        raise RuntimeError(redact(
            'CloudStack error ' + str(payload['errorcode']) + ': ' +
            str(payload.get('errortext', '')), creds
        ))
    return payload

FIELDS = {
    'listZones': ('zone', ['id', 'name', 'allocationstate', 'networktype']),
    'listServiceOfferings': ('serviceoffering', ['id', 'name', 'cpunumber', 'memory', 'iscustomized']),
    'listTemplates': ('template', ['id', 'name', 'displaytext', 'isready', 'size', 'userdataid', 'userdatapolicy']),
    'listNetworks': ('network', ['id', 'name', 'type', 'state', 'zoneid', 'cidr', 'gateway', 'projectid']),
    'listVirtualMachines': ('virtualmachine', ['id', 'name', 'state', 'zoneid', 'serviceofferingid', 'templateid', 'nic']),
    'listVolumes': ('volume', ['id', 'name', 'type', 'state', 'virtualmachineid', 'size']),
    'listResourceLimits': ('resourcelimit', ['resourcetype', 'max']),
}

def command_api(command, fields):
    creds = credentials()
    payload = api(creds, command, **fields)
    if command not in FIELDS:
        print('READ_ONLY_QUERY_SUCCEEDED')
        return
    collection, names = FIELDS[command]
    rows = [{key: item[key] for key in names if key in item}
            for item in payload.get(collection, [])]
    result = {'count': payload.get('count', len(rows)), collection: rows}
    print(json.dumps(result, ensure_ascii=False, indent=2))

def run_tf(args):
    creds = credentials()
    env = os.environ.copy()
    env.update({
        'CLOUDSTACK_API_URL': creds['url'],
        'CLOUDSTACK_API_KEY': creds['key'],
        'CLOUDSTACK_SECRET_KEY': creds['secret'],
        'TF_IN_AUTOMATION': '1',
        'TF_INPUT': '0',
        'CHECKPOINT_DISABLE': '1',
    })
    env.pop('TF_LOG', None)
    env.pop('TF_LOG_PATH', None)
    proc = subprocess.run(
        ['terraform', '-chdir=' + str(TF), *args],
        env=env, capture_output=True, text=True,
        encoding='utf-8', errors='replace'
    )
    print(redact(proc.stdout, creds), end='')
    print(redact(proc.stderr, creds), end='', file=sys.stderr)
    return proc.returncode

def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='mode', required=True)
    query = sub.add_parser('api')
    query.add_argument('command', choices=list(FIELDS))
    query.add_argument('fields', nargs='*')
    tf = sub.add_parser('tf')
    tf.add_argument('args', nargs=argparse.REMAINDER)
    opts = parser.parse_args()
    if opts.mode == 'api':
        command_api(opts.command, dict(pair.split('=', 1) for pair in opts.fields))
        return 0
    return run_tf(opts.args)

if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as error:
        # Do not print a traceback or signed request containing key material.
        print('ERROR:', type(error).__name__, str(error), file=sys.stderr)
        sys.exit(1)
