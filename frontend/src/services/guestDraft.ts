export type DraftFile = { id: string; name: string; blob: Blob }
export type GuestDraft = {
  generationMode?: 'standard' | 'economy';
  files: DraftFile[]; references: DraftFile[]; prompt: string; ratios: string[]; count: number | null;
  overrides: Record<string, object>; rowIds: Record<string, string>; rowCopies: Record<string, string[]>;
}
function database(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open('qingyou-workspace', 1)
    request.onupgradeneeded = () => request.result.createObjectStore('drafts')
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => reject(new Error('浏览器无法保存草稿，请允许网站使用本地存储后重试'))
  })
}
export async function saveGuestDraft(value: GuestDraft | null) {
  const db = await database()
  try {
    await new Promise<void>((resolve, reject) => {
      const transaction = db.transaction('drafts', 'readwrite')
      const store = transaction.objectStore('drafts')
      if (value) store.put(value, 'current'); else store.delete('current')
      transaction.oncomplete = () => resolve()
      transaction.onerror = () => reject(new Error('草稿保存失败，可能是浏览器存储空间不足；图片尚未上传，请保留此页面'))
      transaction.onabort = () => reject(new Error('草稿保存中断，请重试'))
    })
  } finally { db.close() }
}
export async function readGuestDraft(): Promise<GuestDraft | undefined> {
  const db = await database()
  try {
    return await new Promise((resolve, reject) => {
      const request = db.transaction('drafts').objectStore('drafts').get('current')
      request.onsuccess = () => resolve(request.result)
      request.onerror = () => reject(new Error('无法读取草稿，请重试'))
    })
  } finally { db.close() }
}
export function loginTarget() {
  const next = new URLSearchParams(window.location.search).get('next')
  return next?.startsWith('/') && !next.startsWith('//') && !/[\\\r\n]/.test(next) ? next : '/'
}
