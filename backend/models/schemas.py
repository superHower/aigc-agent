from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class MaskRect(BaseModel):
    x1: int
    y1: int
    x2: int
    y2: int


class UploadFileInfo(BaseModel):
    file_id: str
    filename: str
    url: str
    width: int
    height: int
    size: int
    content_type: str


class UploadResponse(BaseModel):
    files: list[UploadFileInfo] = Field(default_factory=list)


class AnalyzeRequest(BaseModel):
    file_ids: list[str] = Field(min_length=1, max_length=50)


class TextBlockView(BaseModel):
    id: str
    bbox: tuple[int, int, int, int]
    position: str
    original: str
    confidence: float | None = None
    mask_url: str


class AnalyzeFileResult(BaseModel):
    file_id: str
    width: int
    height: int
    thumbnail_url: str | None = None
    logo_blocks: list[dict[str, Any]] = Field(default_factory=list)
    text_blocks: list[TextBlockView] = Field(default_factory=list)
    error: str | None = None


class AnalyzeResponse(BaseModel):
    files: list[AnalyzeFileResult] = Field(default_factory=list)


class CreateTaskRequest(BaseModel):
    file_id: str
    mask: MaskRect
    prompt: str
    size: str = "1024x1024"
    quality: str = "high"
    output_format: str = "png"

    @field_validator("prompt")
    @classmethod
    def prompt_must_not_be_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("prompt must not be empty")
        if len(value) > 32000:
            raise ValueError("prompt must not exceed 32000 characters")
        return value

    @field_validator("size")
    @classmethod
    def validate_size(cls, value: str) -> str:
        if value not in {"1024x1024", "1536x1024", "1024x1536", "auto"}:
            raise ValueError("unsupported size")
        return value

    @field_validator("quality")
    @classmethod
    def validate_quality(cls, value: str) -> str:
        if value not in {"low", "medium", "high", "xhigh", "max", "auto"}:
            raise ValueError("unsupported quality")
        return value

    @field_validator("output_format")
    @classmethod
    def validate_output_format(cls, value: str) -> str:
        if value not in {"png", "jpeg", "webp"}:
            raise ValueError("unsupported output format")
        return value


class AdvancedEditRequest(BaseModel):
    source_id: str
    edit_type: Literal["logo", "background", "shade", "bulb"]
    mask: MaskRect | None = None
    reference_file_id: str | None = None
    background: str = ""
    subject: str = "product"
    target: str = "target component"
    color: str = ""
    bulb: str = ""
    brand: str = ""
    position: str = "center"
    size: Literal["1024x1024", "1536x1024", "1024x1536", "auto"] = "auto"
    quality: Literal["low", "medium", "high", "xhigh", "max", "auto"] = "high"
    output_format: Literal["png", "jpeg", "webp"] = "png"


class BatchEditRule(BaseModel):
    model_config = {"extra": "forbid"}
    text_replace_enabled: bool = True
    logo_replace_enabled: bool = False
    logo_reference_file_id: str = ""
    logo_brand: str = ""
    logo_position: str = "center"
    background_replace_enabled: bool = False
    background_prompt: str = ""
    shade_color_enabled: bool = False
    shade_color: str = ""
    bulb_replace_enabled: bool = False
    bulb_prompt: str = ""
    custom_prompt: str = Field(default="", max_length=32000)
    reference_file_ids: list[str] = Field(default_factory=list)
    generation_count: int = Field(default=1, ge=1, le=4)
    size: Literal["1024x1024", "1536x1024", "1024x1536", "auto"] = "auto"
    quality: Literal["low", "medium", "high", "xhigh", "max", "auto"] = "high"
    output_format: Literal["png", "jpeg", "webp"] = "png"
    strategy: Literal["serial"] = "serial"


class TextReplacement(BaseModel):
    model_config = {"extra": "forbid"}
    id: str
    replace: str = Field(default="", max_length=1000)
    enabled: bool = True


class SourceOverrides(BaseModel):
    model_config = {"extra": "forbid"}
    text_blocks: list[TextReplacement] = Field(default_factory=list)


class BatchRequest(BaseModel):
    model_config = {"extra": "forbid"}
    source_ids: list[str] = Field(min_length=1, max_length=50)
    edit_rule: BatchEditRule = Field(default_factory=BatchEditRule)
    per_source_overrides: dict[str, SourceOverrides] = Field(default_factory=dict)

    @field_validator("source_ids")
    @classmethod
    def unique_sources(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("source_ids must be unique")
        return value


class CreationRow(BaseModel):
    model_config = {'extra': 'forbid'}
    id: str = Field(min_length=1, max_length=100)
    source_id: str = ''
    prompt: str = Field(min_length=1, max_length=32000)
    aspect_ratios: list[Literal['original', '1:1', '3:4', '4:3', '9:16', '16:9']] = Field(min_length=1, max_length=6)
    output_count: int = Field(default=1, ge=1, strict=True)
    overridden_fields: list[Literal['prompt', 'aspect_ratios', 'output_count']] = Field(default_factory=list)

    @model_validator(mode='after')
    def validate_settings(self):
        if not self.prompt.strip() or '（已移除的参考图）' in self.prompt or len(set(self.aspect_ratios)) != len(self.aspect_ratios):
            raise ValueError('请填写提示词并选择不重复的比例')
        return self


class MultiImageRequest(BaseModel):
    generation_mode: Literal['standard', 'economy'] = 'standard'
    rows: list[CreationRow] = Field(default_factory=list)
    model_config = {"extra": "forbid"}
    source_ids: list[str] = Field(default_factory=list)
    mode: Literal["shared", "reference", "prompt_group", "free"] = "shared"
    output_count: int = Field(default=1, ge=1, strict=True)
    prompt_group_id: str | None = None
    prompt: str = Field(default="", max_length=32000)
    aspect_ratios: list[Literal["original", "1:1", "3:4", "16:9", "9:16", "4:3"]] = Field(default_factory=lambda: ["original"], min_length=1, max_length=6)
    preserve_natural_proportions: bool = False
    reference_file_id: str | None = None
    reference_file_ids: list[str] = Field(default_factory=list)
    reference_component: str = Field(default="", max_length=1000)
    ocr_enabled: bool = False
    per_source_overrides: dict[str, SourceOverrides] = Field(default_factory=dict)
    quality: Literal["low", "medium", "high", "xhigh", "max", "auto"] = "high"
    generation_kind: Literal['image', 'video'] = 'image'
    video_resolution: Literal['768p', '1080p', '2k'] = '768p'
    video_aspect_ratio: Literal['16:9', '9:16', '1:1', '4:3', '3:4', '21:9'] = '16:9'
    video_mode: Literal['first_last_frame', 'omni_reference'] = 'omni_reference'
    video_duration: int = Field(default=5, ge=4, le=15, strict=True)

    @property
    def reference_ids(self) -> list[str]:
        return self.reference_file_ids or ([self.reference_file_id] if self.reference_file_id else [])

    @model_validator(mode='after')
    def validate_references(self):
        if self.rows:
            from backend.services.references import selected_references
            for row in self.rows:
                selected_references(row.prompt, self.reference_ids)
        if self.reference_file_id and self.reference_file_ids and self.reference_file_ids != [self.reference_file_id]:
            raise ValueError('请勿同时提交不同的单图和多图参考参数')
        if len(set(self.reference_ids)) != len(self.reference_ids):
            raise ValueError('参考图片不能重复')
        if set(self.reference_ids) & set(self.source_ids):
            raise ValueError('参考图片不能同时作为待处理图片')
        if self.reference_file_ids and self.mode not in ('reference', 'free'):
            raise ValueError('当前模式不支持参考图')
        return self

    @model_validator(mode='after')
    def validate_free_creation(self):
        if self.rows:
            if self.mode not in ('shared', 'reference', 'free') or self.generation_kind != 'image' or self.ocr_enabled:
                raise ValueError('逐行创作仅支持图片创作')
            if self.prompt_group_id or self.per_source_overrides or self.reference_component.strip():
                raise ValueError('逐行创作不能混用旧版编辑参数')
            if bool(self.source_ids) == (self.mode == 'free'):
                raise ValueError('创作模式与待处理图片不一致')
            if len({row.id for row in self.rows}) != len(self.rows):
                raise ValueError('创作行不能重复')
            row_sources = [row.source_id for row in self.rows if row.source_id]
            if set(row_sources) != set(self.source_ids):
                raise ValueError('创作行与待处理图片不一致')
            if row_sources and any(not row.source_id for row in self.rows):
                raise ValueError('待处理图片不能与自由创作混合')
            return self
        if self.mode != 'free':
            if not self.source_ids:
                raise ValueError('请上传待处理图片')
            if self.output_count != 1:
                raise ValueError('仅自由创作模式支持指定创作数量')
            return self
        if len(self.source_ids) > 1:
            raise ValueError('自由创作模式最多上传一张图片')
        if not self.prompt.strip():
            raise ValueError('请填写创作提示词')
        if self.ocr_enabled or self.reference_file_id or self.prompt_group_id or self.per_source_overrides or self.reference_component.strip():
            raise ValueError('自由创作模式仅使用一张图片和一个提示词')
        return self

    @model_validator(mode='after')
    def validate_video(self):
        if self.generation_kind != 'video':
            return self
        if self.generation_mode != 'standard':
            raise ValueError('gpt-image-2模式仅支持图片生成')
        if self.mode != 'prompt_group':
            raise ValueError('视频生成请选择一图多提示词模式')
        if self.video_mode == 'first_last_frame' and self.video_resolution != '768p':
            raise ValueError('首尾帧模式仅支持 768P')
        if self.video_resolution != '768p' and self.video_aspect_ratio not in ('16:9', '9:16'):
            raise ValueError('1080P 和 2K 仅支持 16:9、9:16')
        return self

    @field_validator("source_ids", "aspect_ratios")
    @classmethod
    def unique_values(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("values must be unique")
        return value


class PromptPreviewRequest(BaseModel):
    prompt_type: Literal["background", "shade", "bulb", "text", "logo"]
    background: str = ""
    subject: str = "product"
    target: str = "target component"
    color: str = ""
    bulb: str = ""
    original: str = ""
    replace: str = ""
    position: str = "center"
    brand: str = ""


class PromptPreviewResponse(BaseModel):
    prompt_type: str
    prompt: str


class CompositeRequest(BaseModel):
    image_ids: list[str] = Field(min_length=1, max_length=50)
    width: int = Field(default=750, ge=1, le=10000)
    gap: int = Field(default=0, ge=0, le=5000)
    background_color: str = "#FFFFFF"
    padding_top: int = Field(default=0, ge=0, le=10000)
    padding_bottom: int = Field(default=0, ge=0, le=10000)


class CompositeResponse(BaseModel):
    file_id: str
    url: str
    width: int
    height: int
    image_count: int


class RetryRequest(BaseModel):
    job_id: str | None = None
    source_id: str | None = None


class RefineRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=32000)


class JobView(BaseModel):
    row_id: str | None = None
    aspect_ratio: str | None = None
    creation_index: int | None = None
    user_prompt: str = ""
    media_type: Literal['image', 'video'] = 'image'
    source_filename: str | None = None
    prompt: str = ""
    reference_urls: list[str] = Field(default_factory=list)
    duration_seconds: float | None = None
    channel_name: str | None = None
    id: str
    task_id: str
    source_id: str
    step: str
    target_id: str | None = None
    status: str
    retry_count: int
    cancel_requested: bool
    input_path: str
    output_path: str
    output_url: str | None = None
    output_filename: str | None = None
    error: str | None = None
    created_at: datetime
    updated_at: datetime


class TaskView(BaseModel):
    generation_mode: Literal['standard', 'economy'] = 'standard'
    workspace: dict[str, Any] | None = None
    user_prompt: str = ""
    media_type: Literal['image', 'video'] = 'image'
    mode: Literal["shared", "reference", "prompt_group", "free"] | None = None
    credit_summary: dict[str, float] = Field(default_factory=dict)
    auto_retry_count: int = 0
    auto_retry_limit: int = 3
    channel_errors: list[str] = Field(default_factory=list)
    id: str
    status: str
    created_at: datetime
    updated_at: datetime
    total_jobs: int
    completed_jobs: int
    failed_jobs: int
    cancelled_jobs: int
    progress: float = 0
    sources: list[dict[str, Any]] = Field(default_factory=list)
    jobs: list[JobView] = Field(default_factory=list)
    error: str | None = None
    estimated_cost: float = 0
    max_concurrency: int = 3


class CancelResponse(BaseModel):
    task_id: str
    status: str
    cancel_requested_jobs: int
    already_done_jobs: int


class HealthResponse(BaseModel):
    status: str
    models: dict[str, Any]
    capabilities: dict[str, str]
    database: str
