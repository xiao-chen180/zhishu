/**
 * 选项文本清理：大模型生成的选项常自带 "A. "/"B、"/"(C) " 前缀，
 * 而页面本身已单独渲染选项字母徽章，展示时去掉重复前缀，避免出现 "A  A. xxx"。
 */
export function stripOptionLabel(option: string, index: number): string {
  const text = String(option ?? '').trim()
  if (!text) return text
  const letter = String.fromCharCode(65 + index)
  // 仅当选项自身前缀字母与徽章字母一致时才剥离，避免误伤普通文本
  const re = new RegExp(`^[\\s(（\\[【]*${letter}\\s*[)）\\]】.．、:：]\\s*`, 'i')
  const stripped = text.replace(re, '').trim()
  return stripped || text
}
