import { showErrorAlert } from '~/composables/useErrorNotice'

/**
 * 未实现功能的统一提示。
 *
 * 这里原来挂的是「高级版 PRO」购买引导（`useAdvancedFeaturesDialog` + 一整套
 * pro-demos 演示）。开源版既然不含那些能力，就不该继续拿它们做广告；
 * 点不到的功能直接说明「尚未实现」，不再引导购买。
 */
export const useNotImplementedNotice = (defaultLabel = '该功能尚未实现') => {
  // 模板里常常直接 `@click="show"`，Vue 会把 PointerEvent / SubmitEvent 当第一个
  // 参数传进来；之前 String(event) 就变成了 “[object PointerEvent]”。
  // 这里只接受明确的字符串，其余一律回退到默认文案。
  const show = (label) => {
    const text = typeof label === 'string' ? label.trim() : ''
    showErrorAlert(text || defaultLabel)
  }
  return { show }
}
