import { Button, Card, Popconfirm, Upload } from 'antd'
import { PreviewImage } from './PreviewImage'
import { InboxOutlined } from '@ant-design/icons'
import type { UploadProps } from 'antd'
import type { UploadedFile } from '../api/client'
import { numberToChinese } from './ReferencePromptInput'

export function WorkspaceUpload({ title, files, limit, uploadProps, onRemove, onSelect, selectedId, numbered, compact }: {
  numbered?: boolean; compact?: boolean;
  title: string; files: UploadedFile[]; limit: number; uploadProps: UploadProps;
  onRemove: (id: string) => void; onSelect?: (id: string) => void; selectedId?: string;
}) {
  const unlimited = limit === Number.MAX_SAFE_INTEGER
  return <Card title={title} className="panel-card workspace-upload" extra={unlimited ? `${files.length} 张` : `${files.length} / ${limit}`}>
    <Upload.Dragger {...uploadProps} aria-label={`${title}上传区`}>
      <p className="ant-upload-drag-icon"><InboxOutlined /></p>
      <p className="ant-upload-text">{limit === 1 && files.length ? '点击或拖入图片以替换' : unlimited ? '拖入或选择图片' : `拖入或选择图片，最多 ${limit} 张`}</p>
      <p className="ant-upload-hint">PNG、JPG、WebP{limit > 1 ? ' · 按文件名自然排序' : ''}</p>
    </Upload.Dragger>
    <div className={compact ? 'workspace-upload-compact' : numbered ? 'workspace-reference-list' : limit === 1 ? 'workspace-single-image' : 'workspace-upload-grid'}>
      {files.map((file, index) => <div className={`uploaded-item-wrap${selectedId === file.file_id ? ' uploaded-item-active' : ''}`} key={file.file_id}>
        {numbered && <strong>{`\u53c2\u8003\u56fe${numberToChinese(index + 1)}`}</strong>}
        <PreviewImage src={file.url} alt={file.filename} />
        <button disabled={uploadProps.disabled} type="button" className="workspace-upload-filename" onClick={() => onSelect?.(file.file_id)} title={file.filename}>{file.filename}</button>
        <Popconfirm title="移除这张图片？" description="" onConfirm={() => onRemove(file.file_id)} okText="移除" cancelText="取消" disabled={uploadProps.disabled}>
          <Button className="uploaded-item-remove" type="text" danger disabled={uploadProps.disabled} aria-label={`移除${title}：${file.filename}`}>×</Button>
        </Popconfirm>
      </div>)}
    </div>
  </Card>
}
