"""Read saved user input, including tasks created before user_prompt existed."""
import re


_CANVAS_SUFFIX = re.compile(
    r'\n输出画布比例为 \d+:\d+。'
    r'(?:必须保持主体、文字和其他内容的自然比例，禁止拉伸、挤压或变形。'
    r'(?:可调整布局、间距或扩展背景来适配画布，保留完整主体。)?)?$'
)
_REFERENCE_PREFIX = re.compile(
    r'^第一张输入图是当前待处理图片，第二张输入图是参考图。'
    r'用户未提及的部分默认尽量保留；用户明确要求修改的部分按用户要求执行。'
    r'\n请根据以下用户要求编辑第一张图片：\n'
)


def job_user_prompt(rule: dict, job: dict) -> str:
    if 'user_prompt' in rule:
        return rule['user_prompt']
    if not rule.get('multi_image') or rule.get('mode') == 'prompt_group' or rule.get('prompt_group'):
        return ''
    if not job['step'].startswith('custom_'):
        return ''
    prompt = job['prompt']
    if job['step'] == 'custom_retry':
        return prompt
    match = _CANVAS_SUFFIX.search(prompt)
    if not match:
        return ''
    prompt = prompt[:match.start()]
    return _REFERENCE_PREFIX.sub('', prompt, count=1)
