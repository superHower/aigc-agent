"""Durable OpenAI-compatible image requests with provider task recovery."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import time
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import httpx
from PIL import Image

from backend.services.image_editor import ImageEditor
from backend.services import credits
from backend.services.media_storage import scoped, local_file


class ProviderFailure(RuntimeError):
    def __init__(self, status_code=None):
        super().__init__('图片服务暂未完成，请重试恢复原请求')
        self.status_code = status_code


class EconomyImageEditor(ImageEditor):
    def __init__(self, client, registry, snapshots_dir, output_dir, store, channel):
        super().__init__(client, registry, snapshots_dir, output_dir)
        self.store, self.channel = store, channel

    def save(self, job_id, **fields):
        with self.store.transaction() as db:
            db.execute('UPDATE image_provider_requests SET ' + ','.join(f'{key}=?' for key in fields) + ' WHERE job_id=?', (*fields.values(), job_id))

    @scoped
    async def edit(self, *, job_id, input_path, mask_path, reference_paths=None, reference_path=None,
                   prompt, size, quality, output_format, request_timeout, on_dispatch=None):
        def encoded(path):
            path = local_file(path)
            with Image.open(path) as image:
                mime = Image.MIME[image.format]
            return {'image_url': 'data:' + mime + ';base64,' + base64.b64encode(Path(path).read_bytes()).decode('ascii')}

        token = credits.execution_token(self.store, job_id)
        with self.store.transaction() as db:
            saved = db.execute('SELECT * FROM image_provider_requests WHERE job_id=?', (job_id,)).fetchone()
        saved = dict(saved) if saved else None
        key_hash = hashlib.sha256(self.channel['api_key'].encode()).hexdigest()
        base = self.channel['base_url'].rstrip('/')
        if saved and saved['status'] in ('failed', 'cancelled'):
            # Only a confirmed terminal generation may start a new generation.
            saved = None
        if saved:
            if (saved['channel_id'], saved['base_url'], saved['key_hash'], saved['model']) != (self.channel['id'], base, key_hash, self.channel['model']):
                raise ProviderFailure()
            body = json.loads(saved['payload'])
        else:
            body = dict(model=self.channel['model'], prompt=prompt, size=size, quality=quality,
                        output_format=output_format, n=1, response_format='b64_json')
            images = ([input_path] if input_path else []) + (reference_paths or ([reference_path] if reference_path else []))
            if images:
                body['images'] = [encoded(path) for path in images]
            if mask_path:
                body['mask'] = encoded(mask_path)
            saved = dict(job_id=job_id, channel_id=self.channel['id'], base_url=base, key_hash=key_hash,
                         model=self.channel['model'], request_key=uuid4().hex, payload=json.dumps(body),
                         status='submitting', request_id='', result_json=None, execution_token=token)
            with self.store.transaction() as db:
                db.execute('DELETE FROM image_provider_requests WHERE job_id=?', (job_id,))
                db.execute('INSERT INTO image_provider_requests (' + ','.join(saved) + ') VALUES (' + ','.join('?' for _ in saved) + ')', tuple(saved.values()))

        result = json.loads(saved['result_json']) if saved['result_json'] else None
        request_id = saved['request_id']
        headers = {'Authorization': 'Bearer ' + self.channel['api_key'], 'Idempotency-Key': saved['request_key']}
        deadline = time.monotonic() + 1700
        async with httpx.AsyncClient(timeout=request_timeout, follow_redirects=False) as client:
            while result is None and time.monotonic() < deadline:
                try:
                    if request_id:
                        response = await client.get(base + '/images/tasks/' + quote(request_id, safe=''), headers={'Authorization': headers['Authorization']})
                    else:
                        if on_dispatch:
                            on_dispatch()
                        response = await client.post(base + ('/images/edits' if body.get('images') else '/images/generations'), headers=headers, json=body)
                    try:
                        data = response.json()
                    except ValueError:
                        data = {}
                    # A rejected request can carry a gateway trace ID without
                    # creating an image task. Do not poll that trace ID.
                    if not request_id and response.status_code in (400, 401, 402, 403, 404, 405, 413, 415, 422):
                        self.save(job_id, status='failed')
                        raise ProviderFailure(response.status_code)
                    returned_id = data.get('request_id') or (response.headers.get('X-Request-Id') if response.is_success else None)
                    if returned_id:
                        request_id = str(returned_id)
                        self.save(job_id, request_id=request_id, status='polling')
                    if response.status_code in (401, 402, 403):
                        raise ProviderFailure(response.status_code)
                    if data.get('status') in ('failed', 'cancelled'):
                        self.save(job_id, status=data['status'])
                        raise ProviderFailure(response.status_code)
                    if response.is_success and data.get('data') and data.get('status', 'completed') == 'completed':
                        result = data
                        self.save(job_id, status='completed', result_json=json.dumps(data))
                        break
                    if not response.is_success and not request_id and response.status_code not in (408, 429, 466, 477, 488, 499, 500, 502, 503, 504):
                        # Preserve unknown requests, rather than create another paid request.
                        raise ProviderFailure(response.status_code)
                except (httpx.TransportError, httpx.TimeoutException):
                    pass
                await asyncio.sleep(5)
        if result is None:
            raise ProviderFailure()
        item = result['data'][0]
        raw = item.get('b64_json')
        if raw:
            image_bytes = base64.b64decode(raw, validate=True)
        else:
            url = item.get('url', '')
            if not url.startswith('https://'):
                raise ProviderFailure()
            # No provider credentials are sent to result hosts.
            image_bytes = None
            async with httpx.AsyncClient(timeout=120, follow_redirects=True) as media:
                for attempt in range(3):
                    try:
                        async with media.stream('GET', url) as download:
                            download.raise_for_status()
                            chunks, length = [], 0
                            async for chunk in download.aiter_bytes():
                                length += len(chunk)
                                if length > 100 * 1024 * 1024:
                                    raise ProviderFailure()
                                chunks.append(chunk)
                        image_bytes = b''.join(chunks)
                        break
                    except httpx.HTTPError:
                        if attempt == 2:
                            raise ProviderFailure() from None
                        await asyncio.sleep(2)
        with Image.open(io.BytesIO(image_bytes)) as image:
            image.verify()
        self.output_dir.mkdir(parents=True, exist_ok=True)
        output = self.output_dir / f'{job_id}.{output_format}'
        temporary = output.with_suffix(output.suffix + '.tmp')
        temporary.write_bytes(image_bytes)
        temporary.replace(output)
        return output, {'model': saved['model'], 'request_id': request_id}
