"""Probe the economy provider; credentials stay in memory.

Run with .venv/Scripts/python.exe scripts/check-economy-provider.py
Add --generate to test one actual (potentially paid) image request.
Set ECONOMY_BASE_URL / ECONOMY_API_KEY or enter them interactively.
"""
import argparse
import base64
import getpass
import io
import os
import time
from pathlib import Path
from uuid import uuid4

import httpx
from PIL import Image


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--generate', action='store_true')
    parser.add_argument('--model', default='gpt-image-2')
    parser.add_argument('--output', default='tmp/economy-probe.png')
    args = parser.parse_args()
    base = (os.environ.get('ECONOMY_BASE_URL') or input('API Base URL: ')).strip().rstrip('/')
    if not base.startswith('https://'):
        parser.error('Use the HTTPS API endpoint from the provider console.')
    if not base.endswith('/v1'):
        base += '/v1'
    key = (os.environ.get('ECONOMY_API_KEY') or getpass.getpass('API Key: ')).strip()
    headers = {'Authorization': 'Bearer ' + key}

    def read(response):
        print('HTTP', response.status_code, flush=True)
        if not response.is_success:
            # Do not print raw provider errors that might echo credentials.
            raise RuntimeError('API request failed; response body omitted to protect credentials.')
        return response.json()

    with httpx.Client(follow_redirects=False, timeout=60) as client:
        started = time.monotonic()
        data = read(client.get(base + '/models', headers=headers))
        models = [m.get('id') for m in data.get('data', [])]
        print('Models:', models, 'elapsed:', round(time.monotonic() - started, 2), 's', flush=True)
        if not args.generate:
            return
        if args.model not in models:
            raise RuntimeError('Selected model is absent from the model list; no image submitted.')
        request_key = uuid4().hex
        print('Submitting exactly one image. Idempotency-Key:', request_key, flush=True)
        started = time.monotonic()
        response = client.post(base + '/images/generations', headers={**headers, 'Idempotency-Key': request_key},
                               json={'model': args.model, 'prompt': 'A small red toy sailboat on calm blue water, minimal illustration, no text.',
                                     'n': 1, 'size': '1024x1024', 'quality': 'high',
                                     'output_format': 'png', 'response_format': 'b64_json'}, timeout=420)
        # Never resubmit a timed-out POST automatically.
        data = read(response)
        request_id = data.get('request_id') or response.headers.get('X-Request-Id')
        print('Request ID:', request_id, 'status:', data.get('status'), flush=True)
        deadline = time.monotonic() + 900
        while not data.get('data') and data.get('status') not in ('failed', 'cancelled') and request_id and time.monotonic() < deadline:
            time.sleep(5)
            from urllib.parse import quote
            data = read(client.get(base + '/images/tasks/' + quote(request_id, safe=''), headers=headers))
            print('Status:', data.get('status'), flush=True)
        if not data.get('data'):
            raise RuntimeError('No completed image; retain request ID and inspect the original task.')
        item = data['data'][0]
        if item.get('b64_json'):
            raw = base64.b64decode(item['b64_json'], validate=True)
        else:
            url = item.get('url', '')
            if not url.startswith('https://'):
                raise RuntimeError('Invalid result URL.')
            # Result hosts never receive the API credentials.
            result = client.get(url, follow_redirects=True, timeout=120)
            result.raise_for_status()
            raw = result.content
        with Image.open(io.BytesIO(raw)) as image:
            print('Image:', image.format, image.size, len(raw), 'bytes', flush=True)
            extension = {'PNG': '.png', 'JPEG': '.jpg', 'WEBP': '.webp'}.get(image.format)
            image.verify()
        output = Path(args.output)
        if extension:
            output = output.with_suffix(extension)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(raw)
        print('Saved:', output, 'elapsed:', round(time.monotonic() - started, 2), 's')


if __name__ == '__main__':
    try:
        main()
    except (httpx.HTTPError, RuntimeError, ValueError) as error:
        print('Probe failed:', type(error).__name__)
        raise SystemExit(1)
