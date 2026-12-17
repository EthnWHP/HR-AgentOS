import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { ApiError, type Interview } from '../src/api'
import InterviewTranscription from '../src/views/InterviewTranscription.vue'

// 只提供内存中的假媒体设备与接口，不访问麦克风、不发网络请求。
const session = vi.hoisted(() => ({ mode: 'live' }))
const requests = vi.hoisted(() => ({
  transcribeInterview: vi.fn(),
  confirmTranscript: vi.fn(),
  discardTranscript: vi.fn(),
}))
vi.mock('../src/stores/session', () => ({ useSession: () => session }))
vi.mock('../src/api', async (load) => ({
  ApiError: (await load<typeof import('../src/api')>()).ApiError,
  api: requests,
}))

const record = {
  id: 'interview-1',
  candidate_name: '林青',
  job_title: '分析师',
  analysis_status: 'not_started',
  transcript: null,
  evaluation: null,
} as Interview
const transcript = '面试官：如何验证准确性？\n林青：我用 SQL 校验。'
const draft: Interview = {
  ...record,
  draft: {
    id: 'draft-1',
    source: 'media',
    provider: 'dashscope',
    filename: '录音.wav',
    text: '如何验证准确性？我用 SQL 校验。',
    created_at: '2026-12-15T09:00:00Z',
  },
}
const analyzing: Interview = { ...record, analysis_status: 'analyzing', transcript }
const track = { stop: vi.fn() }
const stream = { getTracks: () => [track] }
const getUserMedia = vi.fn()
const createObjectURL = vi.fn()
const revokeObjectURL = vi.fn()

// 模拟浏览器停止后先派发最后一段数据、再派发 stop 的异步顺序。
class Recorder {
  static isTypeSupported = (type: string) => type.startsWith('audio/webm')
  constructor(readonly stream: MediaStream) {}
  state = 'inactive'
  mimeType = 'audio/webm;codecs=opus'
  ondataavailable?: (event: { data: Blob }) => void
  onstop?: () => void
  onerror?: () => void
  start() {
    this.state = 'recording'
  }
  stop() {
    this.state = 'inactive'
    queueMicrotask(() => {
      this.ondataavailable?.({ data: new Blob(['audio'], { type: this.mimeType }) })
      this.onstop?.()
    })
  }
}

function deferred<T>() {
  let finish!: (value: T) => void
  const promise = new Promise<T>((resolve) => (finish = resolve))
  return { promise, finish }
}

enableAutoUnmount(afterEach)
beforeEach(() => {
  vi.resetAllMocks()
  session.mode = 'live'
  requests.transcribeInterview.mockResolvedValue(draft)
  requests.confirmTranscript.mockResolvedValue(analyzing)
  requests.discardTranscript.mockResolvedValue(record)
  vi.stubGlobal('MediaRecorder', Recorder)
  vi.stubGlobal('navigator', { mediaDevices: { getUserMedia } })
  getUserMedia.mockResolvedValue(stream)
  createObjectURL.mockReturnValue('blob:recording')
  vi.stubGlobal(
    'URL',
    class extends URL {
      static createObjectURL = createObjectURL
      static revokeObjectURL = revokeObjectURL
    },
  )
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  HTMLDialogElement.prototype.close = function () {
    this.open = false
    this.dispatchEvent(new Event('close'))
  }
  vi.spyOn(window, 'confirm').mockReturnValue(true)
})
afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

async function open(interview = record, enabled = true, disabled = false) {
  const page = mount(InterviewTranscription, {
    attachTo: document.body,
    props: { interview, enabled, disabled },
  })
  page.vm.open()
  await flushPromises()
  function button(label: string) {
    const target = page
      .findAll('button')
      .find((b) => b.text() === label || b.attributes('aria-label') === label)
    if (!target) throw new Error('缺少操作「' + label + '」')
    return target
  }
  async function click(label: string) {
    await button(label).trigger('click')
    await flushPromises()
  }
  async function choose(file: File) {
    const input = page.get('#media-file')
    Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
    await input.trigger('change')
  }
  async function startRecording() {
    await click('浏览器录音')
    await page.get('#audio-consent').setValue(true)
    await click('开始录音')
  }
  return { page, button, click, choose, startRecording }
}

test('选择文件和拖放仅暂存，空文件、格式错误和超过 100 MiB 的文件均不能发起转写', async () => {
  const { page, button, choose, click } = await open()
  const large = new File(['x'], '超限.mp4')
  Object.defineProperty(large, 'size', { value: 100 * 1024 * 1024 + 1 })
  for (const file of [new File([], '空.wav'), new File(['x'], '附件.txt'), large]) {
    await choose(file)
    expect(page.get('[role=alert]').text()).not.toBe('')
    expect(button('开始转写').attributes('disabled')).toBeDefined()
  }
  const video = new File(['video'], '面试.MP4', { type: 'video/mp4' })
  await page.get('.drop').trigger('drop', { dataTransfer: { files: [video] } })
  expect(page.text()).toContain(video.name)
  expect(button('开始转写').attributes('aria-describedby')).toBe('asr-notice')
  expect(page.get('#asr-notice').text()).toContain('本机提取音轨')
  expect(page.get('#asr-notice').text()).toContain('阿里云 DashScope')
  expect(requests.transcribeInterview).not.toHaveBeenCalled()
  await click('开始转写')
  expect(page.get('.source').text()).toContain('阿里云 DashScope')
  expect(page.find('#asr-notice').exists()).toBe(false)
  expect(requests.transcribeInterview).toHaveBeenCalledWith(record.id, video)
  expect(page.emitted('saved')).toEqual([[draft]])
  expect(page.get<HTMLTextAreaElement>('#transcript-draft').element.value).toBe(draft.draft!.text)
  expect(requests.confirmTranscript).not.toHaveBeenCalled()
  expect(getUserMedia).not.toHaveBeenCalled()
})

test('请求中不能重复提交，转写失败保留已选文件，重试后校对文字再发起分析', async () => {
  const { page, button, click, choose } = await open()
  const result = deferred<Interview>()
  requests.transcribeInterview
    .mockRejectedValueOnce(new ApiError('ASR_BUSY', '已有转写任务正在运行，请稍后重试'))
    .mockReturnValueOnce(result.promise)
  const file = new File(['audio'], '面试.wav', { type: 'audio/wav' })
  await choose(file)
  await click('开始转写')
  expect(page.get('[role=alert]').text()).toContain('已有转写任务正在运行')
  expect(page.text()).toContain(file.name)
  await click('开始转写')
  expect(page.emitted('busy')?.at(-1)).toEqual([true])
  expect(button('转写中…').attributes('disabled')).toBeDefined()
  await click('转写中…')
  await page.get('dialog').trigger('cancel')
  expect(page.get<HTMLDialogElement>('dialog').element.open).toBe(true)
  expect(requests.transcribeInterview).toHaveBeenCalledTimes(2)
  result.finish(draft)
  await flushPromises()
  expect(page.emitted('busy')?.at(-1)).toEqual([false])
  const editor = page.get('#transcript-draft')
  expect(page.text()).toContain('Dify')
  expect(page.text()).toContain('请分行标注')
  await editor.setValue('人'.repeat(50_001))
  expect(page.text()).toContain('最多 50,000 字')
  expect(button('确认并分析').attributes('disabled')).toBeDefined()
  await editor.setValue('   ')
  expect(button('确认并分析').attributes('disabled')).toBeDefined()
  await editor.setValue(transcript)
  await click('确认并分析')
  expect(requests.confirmTranscript).toHaveBeenCalledWith(record.id, draft.draft!.id, transcript)
  expect(page.emitted('saved')).toEqual([[draft], [analyzing]])
  expect(page.get<HTMLDialogElement>('dialog').element.open).toBe(false)
})

test('旧版无服务标识的本机草稿仍能校对，不会重新上传到阿里云', async () => {
  const legacy = { ...draft, draft: { ...draft.draft!, provider: undefined } }
  const { page, click } = await open(legacy, false)
  expect(page.get('.source').text()).toContain('本机转写')
  expect(page.text()).not.toContain('DashScope')
  await page.get('#transcript-draft').setValue(transcript)
  await click('确认并分析')
  expect(requests.transcribeInterview).not.toHaveBeenCalled()
  expect(requests.confirmTranscript).toHaveBeenCalledWith(record.id, legacy.draft.id, transcript)
})

test('腾讯会议草稿可单独校对，原评价归档前需要确认，冲突时保留修改', async () => {
  const cloud: Interview = {
    ...draft,
    transcript: '原始逐字稿',
    draft: {
      ...draft.draft!,
      source: 'tencent',
      provider: null,
      text: '面试官：<script>提问</script>\n林青：回答。',
    },
  }
  const { page, click } = await open(cloud, false)
  expect(page.text()).toContain('腾讯会议')
  expect(page.text()).not.toContain('DashScope')
  expect(page.find('script').exists()).toBe(false)
  const editor = page.get<HTMLTextAreaElement>('#transcript-draft')
  expect(editor.element.value).toBe(cloud.draft!.text)
  await editor.setValue(transcript)
  vi.mocked(window.confirm).mockReturnValueOnce(false)
  await click('确认并分析')
  expect(window.confirm).toHaveBeenCalled()
  expect(requests.confirmTranscript).not.toHaveBeenCalled()
  requests.confirmTranscript.mockRejectedValueOnce(
    new ApiError('DRAFT_CHANGED', '转写草稿已更新，请刷新'),
  )
  await click('确认并分析')
  expect(page.get('[role=alert]').text()).toContain('转写草稿已更新')
  expect(editor.element.value).toBe(transcript)
  expect(page.emitted('saved')).toBeUndefined()
  await click('确认并分析')
  expect(requests.confirmTranscript).toHaveBeenCalledWith(record.id, cloud.draft!.id, transcript)
  expect(requests.transcribeInterview).not.toHaveBeenCalled()
  expect(page.emitted('saved')).toEqual([[analyzing]])
})

test('服务器没有返回可校对的文字时提示刷新，保留用户所选文件', async () => {
  const { page, choose, click } = await open()
  requests.transcribeInterview.mockResolvedValueOnce(record)
  await choose(new File(['audio'], '语音录音.m4a'))
  await click('开始转写')
  expect(page.get('[role=alert]').text()).toContain('未收到转写草稿')
  expect(page.text()).toContain('语音录音.m4a')
  expect(page.emitted('saved')).toBeUndefined()
})

test('取消删除时保留草稿，确认后只丢弃对应版本且不触发分析', async () => {
  const { page, click } = await open(draft)
  vi.mocked(window.confirm).mockReturnValueOnce(false)
  await click('丢弃草稿')
  expect(requests.discardTranscript).not.toHaveBeenCalled()
  expect(page.find('#transcript-draft').exists()).toBe(true)
  await click('丢弃草稿')
  expect(requests.discardTranscript).toHaveBeenCalledWith(record.id, draft.draft!.id)
  expect(page.emitted('saved')).toEqual([[record]])
  expect(requests.confirmTranscript).not.toHaveBeenCalled()
})

test('麦克风需先取得同意，停止后释放设备，预览并主动提交录音', async () => {
  const { page, click, button } = await open()
  await click('浏览器录音')
  expect(button('开始录音').attributes('disabled')).toBeDefined()
  expect(getUserMedia).not.toHaveBeenCalled()
  await page.get('#audio-consent').setValue(true)
  expect(getUserMedia).not.toHaveBeenCalled()
  await click('开始录音')
  expect(getUserMedia).toHaveBeenCalledTimes(1)
  expect(track.stop).not.toHaveBeenCalled()
  await click('停止录音')
  expect(track.stop).toHaveBeenCalled()
  expect(page.get('audio').attributes('src')).toBe('blob:recording')
  expect(page.get('a[download]').attributes('href')).toBe('blob:recording')
  expect(page.get('#asr-notice').text()).toContain('阿里云 DashScope')
  expect(requests.transcribeInterview).not.toHaveBeenCalled()
  await click('开始转写')
  expect(requests.transcribeInterview).toHaveBeenCalledWith(record.id, expect.any(File))
  const file: File = requests.transcribeInterview.mock.calls[0][1]
  expect(file.name).toMatch(/\.webm$/)
  expect(file.size).toBe(5)
  page.unmount()
  expect(revokeObjectURL).toHaveBeenCalledWith('blob:recording')
})

test('拒绝麦克风权限后仍可以从本地文件转写', async () => {
  getUserMedia.mockRejectedValueOnce(new DOMException('用户拒绝', 'NotAllowedError'))
  const { page, click, choose, startRecording } = await open()
  await startRecording()
  expect(page.get('[role=alert]').text()).toContain('麦克风')
  await click('选择文件')
  const file = new File(['x'], '备用.mp3', { type: 'audio/mpeg' })
  await choose(file)
  await click('开始转写')
  expect(requests.transcribeInterview).toHaveBeenCalledWith(record.id, file)
  expect(track.stop).not.toHaveBeenCalled()
})

test('迟到的麦克风授权在卸载后立即释放，不能开始录制', async () => {
  const permission = deferred<typeof stream>()
  getUserMedia.mockReturnValueOnce(permission.promise)
  const { page, startRecording } = await open()
  await startRecording()
  expect(getUserMedia).toHaveBeenCalled()
  page.unmount()
  permission.finish(stream)
  await flushPromises()
  expect(track.stop).toHaveBeenCalled()
  expect(createObjectURL).not.toHaveBeenCalled()
  expect(requests.transcribeInterview).not.toHaveBeenCalled()
})

test.each(['组件卸载', '页面离开'])('录制中%s会释放设备并丢弃迟到的录音数据', async (event) => {
  const { page, startRecording } = await open()
  await startRecording()
  if (event === '组件卸载') page.unmount()
  else window.dispatchEvent(new Event('pagehide'))
  await flushPromises()
  expect(track.stop).toHaveBeenCalled()
  expect(createObjectURL).not.toHaveBeenCalled()
  expect(requests.transcribeInterview).not.toHaveBeenCalled()
})

test('校对时替换 DashScope 编号，保留时间戳、正文内编号和空行', async () => {
  const { page, click } = await open(draft)
  const editor = page.get<HTMLTextAreaElement>('#transcript-draft')
  await editor.setValue(
    '[说话人0] 如何验证？\n[00:01.200] [说话人 1]： 问[说话人0]。\n[说话人1]\n\n原话',
  )
  editor.element.setSelectionRange(0, 0)
  await click('标为面试官')
  await click('标为林青')
  await click('标为林青')
  expect(editor.element.value).toBe(
    '面试官：如何验证？\n[00:01.200] 林青：问[说话人0]。\n林青：\n\n原话',
  )
  expect(page.text()).not.toContain('请分行标注')
})

test('校对按钮保留时间戳、替换已有称呼并逐行前进，取消关闭时保留未提交编辑', async () => {
  const { page, click } = await open(draft)
  const editor = page.get<HTMLTextAreaElement>('#transcript-draft')
  await editor.setValue('[00:01] 候选人：怎么核对？\n[00:11] 说话人2：看指标。')
  editor.element.setSelectionRange(4, 4)
  await click('标为面试官')
  expect(editor.element.selectionStart).toBe(editor.element.value.indexOf('\n') + 1)
  await click('标为林青')
  const result = '[00:01] 面试官：怎么核对？\n[00:11] 林青：看指标。'
  expect(editor.element.value).toBe(result)
  vi.mocked(window.confirm).mockReturnValueOnce(false)
  await click('关闭')
  expect(page.get<HTMLDialogElement>('dialog').element.open).toBe(true)
  expect(editor.element.value).toBe(result)
  await click('关闭')
  expect(page.get<HTMLDialogElement>('dialog').element.open).toBe(false)
  expect(requests.confirmTranscript).not.toHaveBeenCalled()
  expect(requests.discardTranscript).not.toHaveBeenCalled()
})

test('切换面试后，迟到的转写结果不会覆盖新候选人，也不会使父组件一直等待', async () => {
  const delayed = deferred<Interview>()
  requests.transcribeInterview.mockReturnValueOnce(delayed.promise)
  const { page, click, choose } = await open()
  await choose(new File(['video'], '视频.mp4'))
  await click('开始转写')
  await page.setProps({ interview: { ...record, id: 'interview-2' } })
  delayed.finish(draft)
  await flushPromises()
  expect(page.emitted('busy')).toEqual([[true], [false]])
  expect(page.emitted('saved')).toBeUndefined()
  expect(page.get<HTMLDialogElement>('dialog').element.open).toBe(false)
  page.vm.open()
  await flushPromises()
  expect(page.find('#transcript-draft').exists()).toBe(false)
})

test('录音达到时长上限后自动停止，切换输入方式须确认清理录音', async () => {
  vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] })
  const { page, startRecording, click } = await open()
  await startRecording()
  vi.advanceTimersByTime(3600_000)
  await flushPromises()
  expect(track.stop).toHaveBeenCalled()
  expect(page.find('audio').exists()).toBe(true)
  vi.mocked(window.confirm).mockReturnValueOnce(false)
  await click('选择文件')
  expect(page.find('audio').exists()).toBe(true)
  await click('选择文件')
  expect(page.find('#media-file').exists()).toBe(true)
  expect(revokeObjectURL).toHaveBeenCalledWith('blob:recording')
  expect(requests.transcribeInterview).not.toHaveBeenCalled()
})

test('启动录音器失败时同样释放已授权的麦克风', async () => {
  vi.spyOn(Recorder.prototype, 'start').mockImplementationOnce(() => {
    throw new Error('设备异常')
  })
  const { page, startRecording } = await open()
  await startRecording()
  expect(track.stop).toHaveBeenCalled()
  expect(page.get('[role=alert]').text()).toContain('麦克风')
  expect(page.find('audio').exists()).toBe(false)
})

test('浏览器不支持录音时仍可使用文件入口', async () => {
  vi.stubGlobal('MediaRecorder', undefined)
  const { page, click } = await open()
  await click('浏览器录音')
  expect(page.text()).toContain('无法录音')
  expect(getUserMedia).not.toHaveBeenCalled()
  await click('选择文件')
  expect(page.find('#media-file').exists()).toBe(true)
})

test('清除录音需二次确认，清除后再次录制需要重新授权', async () => {
  const { page, button, click, startRecording } = await open()
  await startRecording()
  await click('停止录音')
  vi.mocked(window.confirm).mockReturnValueOnce(false)
  await click('清除录音')
  expect(page.find('audio').exists()).toBe(true)
  await click('清除录音')
  expect(page.find('audio').exists()).toBe(false)
  expect(revokeObjectURL).toHaveBeenCalledWith('blob:recording')
  expect(button('开始录音').attributes('disabled')).toBeDefined()
})

test('DashScope 未启用且无草稿时只提供文本上传指引', async () => {
  const { page } = await open(record, false)
  expect(page.text()).toContain('阿里云 DashScope 语音识别尚未就绪')
  expect(page.find('#media-file').exists()).toBe(false)
  expect(page.find('#audio-consent').exists()).toBe(false)
  expect(getUserMedia).not.toHaveBeenCalled()
})

test.each([
  ['录音中断', (r: Recorder) => r.onerror?.()],
  [
    '录音为空',
    (r: Recorder) => {
      r.ondataavailable?.({ data: new Blob() })
      r.onstop?.()
    },
  ],
  [
    '录音超过 100 MiB',
    (r: Recorder) => {
      const big = new Blob(['x'])
      Object.defineProperty(big, 'size', { value: 100 * 1024 * 1024 + 1 })
      r.ondataavailable?.({ data: big })
    },
  ],
])('%s 时释放麦克风，不生成损坏的预览', async (message, trigger) => {
  const start = vi.spyOn(Recorder.prototype, 'start')
  const { page, startRecording } = await open()
  await startRecording()
  trigger(start.mock.contexts[0] as Recorder)
  await flushPromises()
  expect(page.get('[role=alert]').text()).toContain(message)
  expect(track.stop).toHaveBeenCalled()
  expect(createObjectURL).not.toHaveBeenCalled()
  expect(requests.transcribeInterview).not.toHaveBeenCalled()
})
