/** 「换图」目标：在聊天里右键一张图片 → 更换图片，选中图片库里的另一张替换它。 */
export const useImageReplace = () => {
  const target = useState('image-replace-target', () => null)

  const begin = (payload) => {
    if (!payload || !payload.username || !payload.localId) {
      target.value = null
      return
    }
    target.value = {
      username: String(payload.username),
      localId: Number(payload.localId),
      createTime: Number(payload.createTime || 0)
    }
  }

  const clear = () => {
    target.value = null
  }

  return { target, begin, clear }
}
