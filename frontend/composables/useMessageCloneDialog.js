/** 「复制成一条新消息」弹窗的开关与目标（与修改弹窗同形）。 */
export const useMessageCloneDialog = () => {
  const open = useState('message-clone-dialog-open', () => false)
  const target = useState('message-clone-dialog-target', () => null)
  const meta = useState('message-clone-dialog-meta', () => ({}))

  const openDialog = (message, extra = {}) => {
    target.value = message || null
    meta.value = extra && typeof extra === 'object' ? { ...extra } : {}
    open.value = true
  }
  const closeDialog = () => {
    open.value = false
    target.value = null
    meta.value = {}
  }

  return { open, target, meta, openDialog, closeDialog }
}
