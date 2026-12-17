import { describe, expect, it, vi } from 'vitest'
import { readGeneration, readKnowledge } from '../src/utils/sse'

const done = 'event: done\ndata: {}\n\n'
const final = 'event: final\ndata: {"response":"岗位要求"}\n\n'
const delta = 'event: delta\ndata: {"text":"岗"}\n\n'

function chunks(...strings: string[]) {
  return new ReadableStream<Uint8Array>({
    start(controller) {
      for (const str of strings) controller.enqueue(new TextEncoder().encode(str))
      controller.close()
    },
  })
}

describe('生成流的帧与终态', () => {
  it('收到 final 和 done 后立即释放锁，不取消仍在结束的 HTTP 请求', async () => {
    const cancel = vi.fn()
    let end!: () => void
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(new TextEncoder().encode(final + done))
        end = () => controller.close()
      },
      cancel,
    })
    await expect(readGeneration(stream, vi.fn())).resolves.toMatchObject({ response: '岗位要求' })
    expect(cancel).not.toHaveBeenCalled()
    expect(stream.locked).toBe(false)
    end()
  })

  it('坏帧触发取消，底层取消未完成时也能报告错误', async () => {
    const cancel = vi.fn(() => new Promise<void>(() => {}))
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(new TextEncoder().encode(done))
      },
      cancel,
    })
    await expect(readGeneration(stream, vi.fn())).rejects.toMatchObject({ code: 'STREAM_INTERRUPTED' })
    expect(cancel).toHaveBeenCalledOnce()
    expect(stream.locked).toBe(false)
  })

  it('正文中的 Unicode 分隔符和 [DONE] 只当作内容', async () => {
    const text = '标题\u2028[DONE]\u2029正文'
    const source = chunks('event: final\ndata: ' + JSON.stringify({ response: text }) + '\n\n' + done)
    await expect(readGeneration(source, vi.fn())).resolves.toMatchObject({ response: text })
  })

  it('按字节拆分中文和 CRLF 时能增量展示，忽略注释心跳，按 final 展示完整内容', async () => {
    const source = (
      ': ping\n\nevent: meta\ndata: {"stream":"generate"}\n\n' +
      delta +
      delta +
      final +
      done
    ).replaceAll('\n', '\r\n')
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        for (const byte of new TextEncoder().encode(source)) controller.enqueue(Uint8Array.of(byte))
        controller.close()
      },
    })
    const onText = vi.fn()
    await expect(readGeneration(stream, onText)).resolves.toEqual({ response: '岗位要求', stats: {} })
    expect(onText.mock.calls).toEqual([['岗'], ['岗']])
  })

  it('分帧和粘包均保留标准识别计数，done 后不再消费', async () => {
    const check =
      'event: artifact\ndata: {"kind":"content_check","stats":{"detected_total":100,"detected_dimensions":4}}\n\n'
    const source = chunks(delta + check + 'event: fin', 'al\ndata: {}\n\n' + done + delta)
    const onText = vi.fn()
    await expect(readGeneration(source, onText)).resolves.toEqual({
      response: '岗',
      stats: { detected_total: 100, detected_dimensions: 4 },
    })
    expect(onText).toHaveBeenCalledOnce()
  })

  it('HTTP 200 的业务失败仍保留失败原因与计数', async () => {
    const error =
      'event: error\ndata: {"code":"CONTENT_BELOW_THRESHOLD","message":"总分不足","details":{"detected_total":80}}\n\n'
    await expect(readGeneration(chunks(delta, error + done), vi.fn())).rejects.toMatchObject({
      code: 'CONTENT_BELOW_THRESHOLD',
      message: '总分不足',
      details: { detected_total: 80 },
    })
  })

  it('明确空输出与断流的报错不同', async () => {
    const blank = 'event: final\ndata: {"response":"  "}\n\n'
    await expect(readGeneration(chunks(delta + blank + done), vi.fn())).rejects.toMatchObject({
      code: 'EMPTY_CONTENT',
    })
  })

  it.each([
    ['无 body', null],
    ['增量后断流', delta],
    ['缺 done', final],
    ['缺 final', delta + done],
    ['结束帧被截断', final + done.slice(0, -1)],
    ['畸形 JSON', 'event: delta\ndata: {oops}\n\n' + final + done],
    ['正文类型异常', 'event: delta\ndata: {"text":42}\n\n' + final + done],
    ['缺事件名', 'data: [DONE]\n\n'],
  ])('%s 不得视为成功', async (_, source) => {
    await expect(readGeneration(source === null ? null : chunks(source), vi.fn())).rejects.toMatchObject(
      { code: 'STREAM_INTERRUPTED' },
    )
  })

  it('读取异常报断流，用户取消保留 AbortError', async () => {
    for (const name of ['TypeError', 'AbortError']) {
      const stream = new ReadableStream<Uint8Array>({
        start(controller) {
          controller.error(Object.assign(new Error(), { name }))
        },
      })
      await expect(readGeneration(stream, vi.fn())).rejects.toMatchObject(
        name === 'AbortError' ? { name } : { code: 'STREAM_INTERRUPTED' },
      )
      expect(stream.locked).toBe(false)
    }
  })
})

describe('制度问答的来源与保存状态', () => {
  const frame = (event: string, data: object) =>
    'event: ' + event + '\ndata: ' + JSON.stringify(data) + '\n\n'
  const meta = frame('meta', { conversation_id: 'chat', stream: 'knowledge' })
  const source = { file_name: '手册.md', document_id: 'doc', chunk_index: 1, score: 0.81 }
  const refs = {
    sources: [source, { ...source, document_id: 'own', text: '主管审批' }],
    used_kb: true,
    count: 2,
    rerank_enabled: false,
    rerank_status: 'fallback',
  }
  const sources = frame('sources', refs)
  const answer = { response: '主管审批。', saved: true, message_id: 'm1' }
  const complete = frame('final', answer)

  it('按来源、增量正文、最终答案的顺序消费分帧，保留公开来源的四字段边界', async () => {
    const events: unknown[] = []
    const stream = chunks(
      meta + ': ping\n\n' + sources.slice(0, 31),
      sources.slice(31) + frame('delta', { text: '主管' }),
      complete + done,
    )
    const show = (value: unknown) => events.push(value)
    await expect(readKnowledge(stream, show, show, 'chat')).resolves.toEqual(answer)
    expect(events).toEqual([refs, '主管'])
  })

  it('无来源时保留通用回答标记，收到 done 不代表已保存', async () => {
    const none = { sources: [], count: 0, used_kb: false, rerank_enabled: false }
    const result = { response: '未使用知识库。你好', saved: false, message_id: null }
    const stream = chunks(meta + frame('sources', none) + frame('final', result) + done)
    const onSources = vi.fn()
    await expect(readKnowledge(stream, onSources, vi.fn(), 'chat')).resolves.toEqual(result)
    expect(onSources).toHaveBeenCalledWith(none)
  })

  it('部分内容与保存阶段错误都能被页面识别，错误优先于后续 final', async () => {
    const error = frame('error', {
      code: 'SAVE_FAILED',
      message: '未保存',
      stage: 'persist',
      status: 'failed',
    })
    const stream = chunks(meta, sources, delta, error + complete + done)
    const onText = vi.fn()
    await expect(readKnowledge(stream, vi.fn(), onText, 'chat')).rejects.toMatchObject({
      code: 'SAVE_FAILED',
      message: '未保存',
      details: { stage: 'persist', status: 'failed' },
    })
    expect(onText).toHaveBeenCalledWith('岗')
  })

  it('明确空输出不等于断流，检索失败可以在来源事件之前报告', async () => {
    const stream = chunks(meta + sources + frame('final', { response: '', saved: false }) + done)
    await expect(readKnowledge(stream, vi.fn(), vi.fn(), 'chat')).rejects.toMatchObject({
      code: 'EMPTY_CONTENT',
    })
    const failure = chunks(meta + frame('error', { code: 'RETRIEVAL_FAILED', stage: 'retrieve' }) + done)
    await expect(readKnowledge(failure, vi.fn(), vi.fn(), 'chat')).rejects.toMatchObject({
      code: 'RETRIEVAL_FAILED',
      details: { stage: 'retrieve' },
    })
  })

  it.each([
    ['缺来源', complete + done],
    ['来源晚于正文', delta + sources + complete + done],
    ['重复来源', sources + sources + complete + done],
    ['来源计数矛盾', frame('sources', { ...refs, count: 1 }) + complete + done],
    ['来源字段错误', frame('sources', { ...refs, sources: [source, {}] }) + complete + done],
    ['会话不符', frame('meta', { conversation_id: 'other' }) + sources + complete + done],
    [
      '串入其他线程',
      sources + frame('delta', { thread_id: 'other', text: '敏感内容' }) + complete + done,
    ],
    ['终帧无正文', sources + frame('final', { saved: true, message_id: 'm' }) + done],
    ['已保存但无消息 ID', sources + frame('final', { response: '答案', saved: true }) + done],
    ['无结束事件', sources + complete],
  ])('%s 必须拒绝整个响应', async (_, frames) => {
    const onText = vi.fn()
    await expect(readKnowledge(chunks(meta + frames), vi.fn(), onText, 'chat')).rejects.toMatchObject({
      code: 'STREAM_INTERRUPTED',
    })
    expect(onText).not.toHaveBeenCalled()
  })
})
