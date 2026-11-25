/**
 * 批量修改的「待写入队列」（对应 wxedit 的 pending 思路）。
 *
 * 修改不是每改一条就写一次库：先在弹窗里「暂存」，攒够了一次性提交，
 * 后端 apply_edits 一次备份 + 一次复查 + 失败整体回滚。
 */
export const usePendingEdits = () => {
  const items = useState('pending-message-edits', () => [])

  const keyOf = (item) => `${item?.account || ''}:${item?.table || ''}:${item?.localId || 0}`

  const upsert = (item) => {
    if (!item || !item.table) return
    const normalized = { ...item }
    const next = items.value.filter((existing) => keyOf(existing) !== keyOf(normalized))
    next.push(normalized)
    items.value = next
  }

  const remove = (item) => {
    items.value = items.value.filter((existing) => keyOf(existing) !== keyOf(item))
  }

  const forAccount = (account) =>
    items.value.filter((item) => String(item.account || '') === String(account || ''))

  const clearAccount = (account) => {
    items.value = items.value.filter((item) => String(item.account || '') !== String(account || ''))
  }

  return { items, upsert, remove, forAccount, clearAccount, keyOf }
}
