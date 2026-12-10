/** 将成对的英文直引号 "xx" 显示为中文弯引号 “xx”，仅用于展示，不改动原始数据。 */
export function prettyQuotes(text: string | null | undefined): string {
  if (!text) return ''
  let open = true
  return text.replace(/"/g, () => {
    const q = open ? '“' : '”'
    open = !open
    return q
  })
}
