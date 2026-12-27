// 解析后端保存的 assistant 消息内容。
// 数据库里的 assistant 消息可能是 JSON（如 {"type":"document","data":{"knowledge":...}}），
// 学生端与管理端统一通过这里提取可读文本，避免直接展示原始 JSON。

export type AssistantMessageKind =
  | 'text'
  | 'exercise'
  | 'document'
  | 'mindmap'
  | 'path'
  | 'unknown'

export interface ParsedAssistantMessage {
  kind: AssistantMessageKind
  content: string
  exerciseCount?: number
  jumpLink?: string
}

function stripThink(text: string): string {
  return text
    .replace(/[\s\S]*?<\/think>/g, '')
    .replace(/<\/?think>/g, '')
    .trim()
}

export function parseAssistantMessage(raw: string): ParsedAssistantMessage {
  const text = raw || ''
  try {
    const data = JSON.parse(text)
    if (data && typeof data === 'object') {
      const inner = data.data && typeof data.data === 'object' ? data.data : data

      if (inner.answer) {
        return { kind: 'text', content: stripThink(String(inner.answer)) }
      }
      if (inner.final_response) {
        return { kind: 'text', content: stripThink(String(inner.final_response)) }
      }
      if (data.type === 'exercise' || Array.isArray(inner.exercises)) {
        const list = Array.isArray(inner.exercises) ? inner.exercises : []
        return {
          kind: 'exercise',
          content: `📝 为你生成了 ${list.length} 道练习题`,
          exerciseCount: list.length,
          jumpLink: inner.jump_link || '',
        }
      }
      if (data.type === 'document' || inner.knowledge) {
        return {
          kind: 'document',
          content: stripThink(String(inner.knowledge || JSON.stringify(inner, null, 2))),
        }
      }
      if (data.type === 'mindmap' || inner.mermaid_code || inner.mermaid) {
        return {
          kind: 'mindmap',
          content: stripThink(`🧠 思维导图\n\n${inner.mermaid_code || inner.mermaid || ''}`),
        }
      }
      if (data.type === 'path' || Array.isArray(inner.nodes)) {
        const nodes = Array.isArray(inner.nodes) ? inner.nodes : []
        return {
          kind: 'path',
          content: stripThink(
            `📚 学习路径：${inner.title || ''}\n\n共 ${nodes.length} 个知识点`
          ),
        }
      }
      return { kind: 'unknown', content: stripThink(JSON.stringify(inner, null, 2)) }
    }
  } catch {
    // 非 JSON 纯文本，直接按文本展示
  }
  return { kind: 'text', content: stripThink(text) }
}

/** 供管理后台等纯文本/Markdown 展示场景使用 */
export function formatAssistantContent(raw: string): string {
  const parsed = parseAssistantMessage(raw)
  if (parsed.kind === 'exercise') {
    return parsed.jumpLink ? `${parsed.content}\n\n${parsed.jumpLink}` : parsed.content
  }
  return parsed.content
}
