from __future__ import annotations

import re
from pathlib import Path
from uuid import uuid4

from PIL import Image, ImageOps

from backend.models.schemas import AnalyzeFileResult, MultiImageRequest
from backend.services.mask_generator import create_mask
from backend.services.references import selected_references, input_description, chinese_number
from backend.services.prompt_builder import PromptContext, PromptType, build_prompt


RATIO_LABELS = {"original": "原比例", "1:1": "1比1", "3:4": "3比4", "16:9": "16比9", "9:16": "9比16", "4:3": "4比3"}
RATIO_SIZES = {"1:1": (1024, 1024), "3:4": (900, 1200), "16:9": (1600, 900), "9:16": (900, 1600), "4:3": (1200, 900)}


def reference_input_description(count: int) -> str:
    # Legacy non-workspace requests keep their positional description.
    if count == 1:
        return '第一张输入图是当前待处理图片，第二张输入图是参考图。'
    return '第一张输入图是当前待处理图片，' + '，'.join(
        f'第{chinese_number(index + 2)}张输入图是参考图{chinese_number(index + 1)}' for index in range(count)
    ) + '。'


def natural_key(name: str) -> list[tuple[int, object]]:
    return [(1, int(part)) if part.isdigit() else (0, part.casefold()) for part in re.split(r"(\d+)", name)]


def safe_stem(name: str) -> str:
    basename = name.replace("\\", "/").rsplit("/", 1)[-1]
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(basename).stem).strip(" .")[:100] or "图片"


def plan_multi_image(payload: MultiImageRequest, sources: dict, analyses: dict[str, AnalyzeFileResult], data_dir: Path, prompt_group: dict | None = None):
    if payload.rows:
        jobs, chains = [], {}
        rule = {'multi_image': True, 'mode': payload.mode, 'quality': payload.quality,
                'size': 'auto', 'output_format': 'png', 'outputs': {}, 'user_prompt': '\n'.join(dict.fromkeys(row.prompt for row in payload.rows)),
                'workspace': payload.model_dump(), 'reference_paths': []}
        for row_index, row in enumerate(payload.rows, 1):
            selected = selected_references(row.prompt, payload.reference_ids)
            single = payload.model_copy(update={'rows': [], 'source_ids': [row.source_id] if row.source_id else [],
                'mode': 'free', 'reference_file_id': None, 'reference_file_ids': selected, 'prompt': row.prompt, 'aspect_ratios': row.aspect_ratios, 'output_count': row.output_count})
            ids, row_jobs, row_chains, row_rule = plan_multi_image(single, sources, analyses, data_dir)
            if not row.source_id:
                rule['text_to_image'] = row_rule.get('text_to_image', False)
            rule['reference_paths'] = row_rule.get('reference_paths', [])
            rule['display_reference_paths'] = [sources[ref]['path'] for ref in payload.reference_ids]
            for index, job in enumerate(row_jobs):
                options = row_rule['outputs'][job['id']]
                options['reference_paths'] = [sources[ref]['path'] for ref in (selected if row.source_id else selected[1:])]
                options['reference_file_ids'] = selected
                canvas = job['prompt'][job['prompt'].rfind('\n输出画布比例为 '):]
                description = input_description(selected, payload.reference_ids, bool(row.source_id))
                instruction = '请根据以下用户要求编辑第一张图片：' if row.source_id else '请根据以下用户要求创作：'
                job['prompt'] = (description + '\n' if description else '') + '用户未提及的部分默认尽量保留；用户明确要求修改的部分按用户要求执行。\n' + instruction + '\n' + row.prompt.strip() + canvas
                if sum(other.source_id == row.source_id for other in payload.rows) > 1:
                    options['filename'] = f"行{row_index:02d}-{options['filename']}"
                options.update(row_id=row.id, user_prompt=row.prompt,
                    aspect_ratio=row.aspect_ratios[index % len(row.aspect_ratios)],
                    creation_index=index // len(row.aspect_ratios) + 1)
                rule['outputs'][job['id']] = options
            jobs.extend(row_jobs)
            for source_id, chain in row_chains.items():
                chains.setdefault(source_id, []).extend(chain)
        return list(chains) if payload.source_ids else [], jobs, chains, rule
    if payload.generation_kind == 'video':
        validate_prompt_group_request(payload)
        if not prompt_group or not prompt_group.get('templates'):
            raise ValueError('请选择非空的提示词组')
        from backend.services.video import image_data
        source_id = payload.source_ids[0]
        paths = [sources[source_id]['path']]
        for path in paths:
            image_data(Path(path))
        rule = {'generation_kind': 'video', 'mode': 'prompt_group', 'multi_image': True,
                'prompt_group': prompt_group, 'outputs': {}, 'video': {
                    'resolution': payload.video_resolution, 'ratio': payload.video_aspect_ratio,
                    'duration': payload.video_duration, 'mode': payload.video_mode, 'paths': paths}}
        jobs = []
        for index, template in enumerate(prompt_group['templates'], 1):
            job_id = f'video_{uuid4().hex}'
            prompt = template['content'].strip()
            if payload.prompt.strip():
                prompt += '\n' + payload.prompt.strip()
            if len(prompt) > 32000:
                raise ValueError('组内提示词不能超过 32000 字符')
            jobs.append({'id': job_id, 'source_id': source_id, 'step': f'prompt_{index}',
                         'target_id': template['id'], 'prompt': prompt, 'input_path': paths[0], 'mask_path': ''})
            rule['outputs'][job_id] = {'variant': True, 'filename': f"{safe_stem(sources[source_id]['original_name'])}-{index:02d}-{safe_stem(template['name'])}.mp4"}
        return [source_id], jobs, {source_id: jobs}, rule
    if payload.mode == 'free':
        if not payload.source_ids and not payload.reference_ids:
            jobs = []
            rule = {'size': 'auto', 'quality': payload.quality, 'output_format': 'png', 'multi_image': True,
                    'user_prompt': payload.prompt, 'mode': 'free', 'text_to_image': True, 'output_count': payload.output_count, 'outputs': {}}
            for index in range(1, payload.output_count + 1):
                for ratio in payload.aspect_ratios:
                    width, height = (1024, 1024) if ratio == 'original' else RATIO_SIZES[ratio]
                    job_id = f'multi_{uuid4().hex}'
                    prompt = payload.prompt.strip() + f'\n输出画布比例为 {width}:{height}。'
                    if ratio != "original":
                        prompt += '必须保持主体、文字和其他内容的自然比例，禁止拉伸、挤压或变形。可调整布局、间距或扩展背景来适配画布，保留完整主体。'
                    jobs.append({'id': job_id, 'source_id': '', 'step': f'custom_free_{index}_{ratio}',
                                 'target_id': ratio, 'prompt': prompt, 'input_path': '', 'mask_path': ''})
                    label = '默认1比1' if ratio == 'original' else RATIO_LABELS[ratio]
                    rule['outputs'][job_id] = {'variant': True, 'filename': f'自由创作-{index:02d}-{label}.png',
                        'width': width, 'height': height,
                        'size': '1024x1024' if width == height else '1536x1024' if width > height else '1024x1536'}
            return [], jobs, {'': jobs}, rule
        input_ids = payload.source_ids + payload.reference_ids
        source_id = input_ids[0]
        remaining = input_ids[1:]
        single = payload.model_copy(update={'mode': 'reference' if remaining else 'shared', 'output_count': 1,
            'source_ids': [source_id], 'reference_file_id': None, 'reference_file_ids': remaining})
        ids, variants, _, rule = plan_multi_image(single, sources, analyses, data_dir)
        if not payload.source_ids and payload.reference_ids:
            description = input_description(payload.reference_ids, payload.reference_ids, False)
            for variant in variants:
                canvas_instruction = variant['prompt'][variant['prompt'].rfind('\n输出画布比例为 '):]
                variant['prompt'] = description + '\n请根据以下用户要求创作：\n' + payload.prompt.strip() + canvas_instruction
        variant_outputs = rule['outputs']
        rule['outputs'] = {}
        jobs = []
        rule.update(mode='free', output_count=payload.output_count, user_prompt=payload.prompt)
        rule['display_reference_paths'] = [sources[ref]['path'] for ref in payload.reference_ids]
        for index in range(1, payload.output_count + 1):
            for original in variants:
                job_id = f'multi_{uuid4().hex}'
                jobs.append({**original, 'id': job_id, 'step': f'custom_free_{index}_{original["target_id"]}'})
                ratio_suffix = f'-{RATIO_LABELS[original["target_id"]]}' if len(variants) > 1 or original['target_id'] != 'original' else ''
                rule['outputs'][job_id] = {**variant_outputs[original['id']], 'filename': f"{safe_stem(sources[source_id]['original_name'])}-自由创作-{index:02d}{ratio_suffix}.png"}
        return ids, jobs, {source_id: jobs}, rule
    if payload.mode == 'prompt_group':
        validate_prompt_group_request(payload)
        if not prompt_group or not prompt_group.get('templates'):
            raise ValueError('请选择非空的提示词组')
        source_id = payload.source_ids[0]
        jobs = []
        rule = {'size': 'auto', 'quality': payload.quality, 'output_format': 'png', 'multi_image': True,
                'mode': 'prompt_group', 'reference_paths': [], 'outputs': {}, 'prompt_group': prompt_group}
        for index, template in enumerate(prompt_group['templates'], 1):
            prompt = template['content'].strip()
            if payload.prompt.strip():
                prompt += '\n' + payload.prompt.strip()
            if len(prompt) > 32000:
                raise ValueError('组内提示词与补充要求合计不能超过 32000 字符')
            single = payload.model_copy(update={'mode': 'shared', 'prompt': prompt})
            _, variants, _, variant_rule = plan_multi_image(single, sources, analyses, data_dir)
            for job in variants:
                ratio = job['target_id']
                job['step'] = f'prompt_{index}'
                job['target_id'] = template['id']
                options = variant_rule['outputs'][job['id']]
                ratio_suffix = f'-{RATIO_LABELS[ratio]}' if len(variants) > 1 or ratio != 'original' else ''
                options['filename'] = f"{safe_stem(sources[source_id]['original_name'])}-{index:02d}-{safe_stem(template['name'])}{ratio_suffix}.png"
                options['prompt_template_name'] = template['name']
                rule['outputs'][job['id']] = options
            jobs.extend(variants)
        return [source_id], jobs, {source_id: jobs}, rule
    if payload.mode == "shared" and not payload.prompt.strip():
        raise ValueError("请填写通用提示词")
    if payload.mode == "reference":
        if not payload.reference_ids or any(ref not in sources for ref in payload.reference_ids):
            raise ValueError("请选择有效的参考图片")
        if set(payload.reference_ids) & set(payload.source_ids):
            raise ValueError("参考图片不能同时作为待处理图片")
        if payload.ocr_enabled:
            raise ValueError("参考图组合模式不启用 OCR")
        if not payload.prompt.strip() and not payload.reference_component.strip():
            raise ValueError("请填写编辑要求")
    source_ids = sorted(payload.source_ids, key=lambda source_id: natural_key(sources[source_id]["original_name"]))
    rule = {"size": "auto", "quality": payload.quality, "output_format": "png", "multi_image": True, "mode": payload.mode,
            "reference_paths": [sources[ref]["path"] for ref in payload.reference_ids] if payload.mode == "reference" else [], "user_prompt": payload.prompt, "outputs": {}}
    jobs = []
    source_jobs = {}
    used_names = set()
    for source_id in source_ids:
        source = sources[source_id]
        chain = []
        if payload.ocr_enabled:
            analysis = analyses.get(source_id)
            if analysis is None or analysis.error:
                raise ValueError(f"请先完成图片 OCR 识别：{source['original_name']}")
            blocks = {block.id: block for block in analysis.text_blocks}
            overrides = payload.per_source_overrides.get(source_id)
            for replacement in overrides.text_blocks if overrides else []:
                if not replacement.enabled or not replacement.replace.strip():
                    continue
                block = blocks.get(replacement.id)
                if block is None:
                    raise ValueError(f"未知文字块：{replacement.id}")
                if block.original.strip() == replacement.replace.strip():
                    continue
                mask_id = block.mask_url.rsplit("/", 1)[-1]
                mask_path = data_dir / "masks" / f"multi_{uuid4().hex}.png"
                create_mask(source["width"], source["height"], block.bbox, mask_path)
                job_id = f"multi_{uuid4().hex}"
                chain.append({"id": job_id, "source_id": source_id, "step": f"text_{block.id}", "target_id": mask_id,
                              "prompt": build_prompt(PromptContext(prompt_type=PromptType.TEXT, original=block.original, replace=replacement.replace, position=block.position)),
                              "input_path": source["path"], "mask_path": str(mask_path)})
                rule["outputs"][job_id] = {"filename": f"{safe_stem(source['original_name'])}-文字{block.id}.png"}
        full_mask = data_dir / "masks" / f"multi_{uuid4().hex}.png"
        create_mask(source["width"], source["height"], (0, 0, source["width"], source["height"]), full_mask)
        for ratio in payload.aspect_ratios:
            width, height = (source["width"], source["height"]) if ratio == "original" else RATIO_SIZES[ratio]
            prompt = payload.prompt.strip()
            if payload.mode == "reference":
                # Keep supporting replacement-only requests from older clients.
                instructions = prompt or f"请把第一张图的【{payload.reference_component.strip()}】替换为第二张图的对应内容，其他内容不变。"
                prompt = (
                    reference_input_description(len(payload.reference_ids))
                    + "用户未提及的部分默认尽量保留；用户明确要求修改的部分按用户要求执行。"
                    f"\n请根据以下用户要求编辑第一张图片：\n{instructions}"
                )
            prompt += f"\n输出画布比例为 {width}:{height}。"
            if ratio != "original":
                prompt += "必须保持主体、文字和其他内容的自然比例，禁止拉伸、挤压或变形。可调整布局、间距或扩展背景来适配画布，保留完整主体。"
            job_id = f"multi_{uuid4().hex}"
            base = f"{safe_stem(source['original_name'])}-{RATIO_LABELS[ratio]}"
            filename = f"{base}.png"
            suffix = 2
            while filename.casefold() in used_names:
                filename = f"{base}-{suffix}.png"
                suffix += 1
            used_names.add(filename.casefold())
            rule["outputs"][job_id] = {"filename": filename, "width": width, "height": height, "variant": True,
                                       "reference_paths": [sources[ref]["path"] for ref in payload.reference_ids],
                                       "size": "1024x1024" if width == height else "1536x1024" if width > height else "1024x1536"}
            chain.append({"id": job_id, "source_id": source_id, "step": f"custom_{ratio}", "target_id": ratio,
                          "prompt": prompt, "input_path": source["path"], "mask_path": str(full_mask)})
        jobs.extend(chain)
        source_jobs[source_id] = chain
    return source_ids, jobs, source_jobs, rule


def validate_prompt_group_request(payload: MultiImageRequest):
    if len(payload.source_ids) != 1:
        raise ValueError('一图多提示词模式请选择一张图片')
    if not payload.prompt_group_id:
        raise ValueError('请选择提示词组')
    if payload.ocr_enabled or payload.reference_ids or payload.per_source_overrides:
        raise ValueError('一图多提示词模式不启用参考图或 OCR')


def fit_output(path: Path, width: int, height: int) -> None:
    with Image.open(path) as image:
        result = ImageOps.pad(image.convert("RGB"), (width, height), method=Image.Resampling.LANCZOS, color="white")
        temporary = path.with_suffix(path.suffix + '.tmp')
        result.save(temporary, "PNG")
    temporary.replace(path)
