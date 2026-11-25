/** 修改消息弹窗的开关、目标消息与附加信息（username 等）。 */
export const useMessageEditDialog = () => {
  const open = useState('message-edit-dialog-open', () => false)
  const target = useState('message-edit-dialog-target', () => null)
  const meta = useState('message-edit-dialog-meta', () => ({}))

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
