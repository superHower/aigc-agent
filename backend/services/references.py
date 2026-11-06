"""Reference names and step selections shared by planning and validation."""
import re


def chinese_number(value: int) -> str:
    digits = '零一二三四五六七八九'
    if value < 10:
        return digits[value]
    for unit, label in ((100000000, '亿'), (10000, '万'), (1000, '千'), (100, '百'), (10, '十')):
        if value >= unit:
            head, tail = divmod(value, unit)
            prefix = '' if unit == 10 and head == 1 else chinese_number(head)
            remainder = ('一' if unit > 10 and 10 <= tail < 20 else '') + chinese_number(tail) if tail else ''
            return prefix + label + ('零' if tail and tail < unit // 10 else '') + remainder
    raise ValueError('Invalid reference number')


def reference_label(index: int) -> str:
    return '参考图' + chinese_number(index + 1)


def selected_references(prompt: str, ids: list[str]) -> list[str]:
    if '参考图X' in prompt:
        raise ValueError('请先点击一键参考或替换参考图X占位符')
    names = {reference_label(index): file_id for index, file_id in enumerate(ids)}
    names.update({'参考图' + str(index + 1): file_id for index, file_id in enumerate(ids)})
    selected = []
    if '（已移除的参考图）' in prompt:
        raise ValueError('请处理已移除的参考图引用')
    for match in re.finditer(r'参考图(?:[零一二三四五六七八九十百千万亿]+|\d+)', prompt):
        name = match.group()
        if name not in names:
            raise ValueError(f'{name}尚未上传或编号无效')
        if names[name] not in selected:
            selected.append(names[name])
    if len(selected) > 3:
        raise ValueError('本步骤最多引用 3 张参考图')
    return selected


def input_description(selected: list[str], all_ids: list[str], has_source: bool) -> str:
    parts = ['第一张输入图是当前待处理图片'] if has_source else []
    for position, file_id in enumerate(selected, 1 + int(has_source)):
        parts.append(f'第{chinese_number(position)}张输入图是{reference_label(all_ids.index(file_id))}')
    return '；'.join(parts) + '。' if parts else ''
