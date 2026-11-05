import pytest

from backend.services.user_prompt import job_user_prompt


@pytest.mark.parametrize('suffix', ['', '必须保持主体、文字和其他内容的自然比例，禁止拉伸、挤压或变形。可调整布局、间距或扩展背景来适配画布，保留完整主体。'])
@pytest.mark.parametrize('reference', [False, True])
def test_legacy_user_prompt_removes_only_generated_wrappers(suffix, reference):
    original = '更换背景\n保留文字\n输出画布比例为 1:1。这句是用户输入'
    prefix = ('第一张输入图是当前待处理图片，第二张输入图是参考图。'
              '用户未提及的部分默认尽量保留；用户明确要求修改的部分按用户要求执行。'
              '\n请根据以下用户要求编辑第一张图片：\n') if reference else ''
    job = {'step': 'custom_original', 'prompt': prefix + original + '\n输出画布比例为 800:800。' + suffix}
    assert job_user_prompt({'multi_image': True}, job) == original


def test_saved_input_takes_precedence_and_unknown_prompt_is_hidden():
    job = {'step': 'custom_original', 'prompt': '系统提示词'}
    assert job_user_prompt({'multi_image': True, 'user_prompt': ' 用户原文 '}, job) == ' 用户原文 '
    assert job_user_prompt({'multi_image': True}, job) == ''
    assert job_user_prompt({'multi_image': True, 'user_prompt': ''}, job) == ''
