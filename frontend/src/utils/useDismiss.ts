import { onBeforeUnmount, onMounted, type Ref } from 'vue'

/**
 * 受控弹层的关闭行为：按 Esc 或点击弹层/触发按钮之外的区域时关闭。
 * keepSelector 命中的元素（触发按钮、弹层本身、弹层内下拉等）不会触发关闭。
 */
export function useDismiss<T>(open: Ref<T | null>, keepSelector: string) {
  function onKey(e: KeyboardEvent) {
    if (e.key === 'Escape' && open.value !== null) open.value = null
  }
  function onPointer(e: PointerEvent) {
    if (open.value === null) return
    const target = e.target as Element | null
    if (target?.closest(`${keepSelector}, .el-popper`)) return
    open.value = null
  }
  onMounted(() => {
    window.addEventListener('keydown', onKey, true)
    document.addEventListener('pointerdown', onPointer, true)
  })
  onBeforeUnmount(() => {
    window.removeEventListener('keydown', onKey, true)
    document.removeEventListener('pointerdown', onPointer, true)
  })
}
