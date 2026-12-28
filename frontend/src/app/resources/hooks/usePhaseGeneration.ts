'use client'
import { useState, useCallback, useRef } from 'react'
import { resourceApi } from '@/lib/api'
import { getStudentId } from '@/lib/student'

interface PhaseGenerationState {
  status: 'idle' | 'generating' | 'done' | 'error'
  progress: number
  current_agent: string
  message: string
  error: string | null
  result: {
    resource_id: string
    knowledge_point: string
    phase: string
    content: Record<string, unknown>
  } | null
}

// 进度阶段 → 展示的 agent / 文案（用于把后端进度映射到 UI）
const PHASE_LABELS: Array<{ until: number; agent: string; message: string }> = [
  { until: 0.2, agent: 'profile', message: '正在读取学习画像...' },
  { until: 0.6, agent: 'document', message: '正在生成学习内容...' },
  { until: 0.8, agent: 'validator', message: '正在进行质量校验...' },
  { until: 1.0, agent: 'storage', message: '正在保存资源...' },
]

function labelForProgress(progress: number) {
  const p = Math.max(0, Math.min(progress, 1))
  const hit = PHASE_LABELS.find((s) => p <= s.until)
  return hit ?? PHASE_LABELS[PHASE_LABELS.length - 1]
}

export function usePhaseGeneration() {
  const [state, setState] = useState<PhaseGenerationState>({
    status: 'idle',
    progress: 0,
    current_agent: '',
    message: '',
    error: null,
    result: null,
  })

  // 保存 SSE 取消句柄，用于 reset 时中断连接
  const stopRef = useRef<(() => void) | null>(null)

  const start = useCallback((knowledge_point: string, phase: string) => {
    const studentId = getStudentId()
    if (!studentId) return

    setState({
      status: 'generating',
      progress: 0,
      current_agent: 'document',
      message: '正在生成学习资源...',
      error: null,
      result: null,
    })

    stopRef.current = resourceApi.generateLearningPackageStream(
      studentId,
      knowledge_point,
      phase,
      (e) => {
        switch (e.type) {
          case 'progress': {
            const p = Math.round((e.progress ?? 0) * 100)
            const lbl = labelForProgress(e.progress ?? 0)
            setState((prev) =>
              prev.status !== 'generating'
                ? prev
                : {
                    ...prev,
                    progress: p,
                    current_agent: lbl.agent,
                    message: e.message || lbl.message,
                  },
            )
            break
          }
          case 'result': {
            setState((prev) => ({
              ...prev,
              status: 'done',
              progress: 100,
              current_agent: '',
              message: '生成完成',
              result: (e.data ?? {}) as PhaseGenerationState['result'],
            }))
            break
          }
          case 'error': {
            setState((prev) => ({
              ...prev,
              status: 'error',
              progress: 0,
              current_agent: '',
              message: '',
              error: e.message ?? '生成失败，请重试',
            }))
            break
          }
          // done / token 等事件忽略（token 目前不产出）
        }
      },
    )
  }, [])

  const reset = useCallback(() => {
    stopRef.current?.()
    stopRef.current = null
    setState({
      status: 'idle',
      progress: 0,
      current_agent: '',
      message: '',
      error: null,
      result: null,
    })
  }, [])

  return { state, start, reset }
}
