from __future__ import annotations

import base64
import hashlib
import json
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from openai import AsyncOpenAI
from backend.services.media_storage import scoped, local_file


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ImageEditor:
    def __init__(self, client: AsyncOpenAI, model_registry: Any, snapshots_dir: Path, output_dir: Path) -> None:
        self.client = client
        self.model_registry = model_registry
        self.snapshots_dir = snapshots_dir
        self.output_dir = output_dir

    @scoped
    async def edit(
        self,
        *,
        job_id: str,
        input_path: Path | None,
        mask_path: Path | None,
        reference_path: Path | None = None,
        reference_paths: list[Path] | None = None,
        prompt: str,
        size: str,
        quality: str,
        output_format: str,
        request_timeout: float,
        on_dispatch=None,
    ) -> tuple[Path, dict[str, Any]]:
        input_path = local_file(input_path) if input_path else None
        mask_path = local_file(mask_path) if mask_path else None
        reference_path = local_file(reference_path) if reference_path else None
        reference_paths = [local_file(path) for path in reference_paths] if reference_paths else None
        input_bytes = input_path.read_bytes() if input_path else b''
        mask_bytes = mask_path.read_bytes() if mask_path else b''
        model = self.model_registry.resolved_model("edit")
        started_at = _utc_now()
        snapshot = {
            "job_id": job_id,
            "input_path": str(input_path) if input_path else None,
            "input_sha256": hashlib.sha256(input_bytes).hexdigest(),
            "mask_path": str(mask_path) if mask_path else None,
            "mask_sha256": hashlib.sha256(mask_bytes).hexdigest(),
            "reference_paths": [str(path) for path in (reference_paths or ([reference_path] if reference_path else []))],
            "prompt": prompt,
            "model": model,
            "size": size,
            "quality": quality,
            "output_format": output_format,
            "started_at": started_at,
        }
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)
        snapshot_path = self.snapshots_dir / f"{job_id}_input.json"
        snapshot_path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")

        with ExitStack() as stack:
            image_file = stack.enter_context(input_path.open("rb")) if input_path else None
            mask_file = stack.enter_context(mask_path.open("rb")) if mask_path else None
            image_inputs = [image_file] if image_file else []
            reference_files = [stack.enter_context(path.open("rb")) for path in (reference_paths or ([reference_path] if reference_path else []))]
            image_inputs.extend(reference_files)
            if on_dispatch:
                on_dispatch()
            method = self.client.images.edit if input_path else self.client.images.generate
            image_options = {'image': image_inputs, 'mask': mask_file} if input_path else {}
            result = await method(
                model=model,
                **image_options,
                prompt=prompt,
                size=size,
                quality=quality,
                output_format=output_format,
                n=1,
                timeout=request_timeout,
            )

        if not result.data:
            raise RuntimeError("image edit returned no output")
        item = result.data[0]
        encoded = getattr(item, "b64_json", None)
        if not encoded:
            raise RuntimeError("image edit returned no b64_json output")
        image_bytes = base64.b64decode(encoded)
        output_dir = self.output_dir
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / f"{job_id}.{output_format}"
        temporary = output_path.with_suffix(output_path.suffix + '.tmp')
        temporary.write_bytes(image_bytes)
        temporary.replace(output_path)
        snapshot.update(
            {
                "finished_at": _utc_now(),
                "output_path": str(output_path),
                "output_sha256": hashlib.sha256(image_bytes).hexdigest(),
            }
        )
        snapshot_path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
        return output_path, snapshot
