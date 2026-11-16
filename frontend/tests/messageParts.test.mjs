import assert from 'node:assert/strict'
import test from 'node:test'
import { splitMessageParts, updateMessageParts } from '../src/components/chat/messageParts.ts'

test('progress stays out of the answer; completion repairs text and phase without duplication', () => {
  let parts = []
  const update = (event) => { parts = updateMessageParts(parts, event) }
  update({ type: 'message_updated', message_id: 'progress', phase: 'commentary', text: '' })
  update({ type: 'text_delta', message_id: 'progress', phase: 'commentary', delta: '正在检查资料' })
  assert.equal(splitMessageParts(parts).text, '')
  assert.equal(splitMessageParts(parts).progress[0].text, '正在检查资料')
  update({ type: 'message_updated', message_id: 'answer', phase: null, text: '' })
  update({ type: 'text_delta', message_id: 'answer', delta: '答案' })
  update({ type: 'message_updated', message_id: 'answer', phase: 'final_answer', text: '完整答案' })
  assert.equal(splitMessageParts(parts).text, '完整答案')
  assert.equal(parts.length, 2)
  // Replaying the persisted parts produces exactly the same projection.
  assert.deepEqual(splitMessageParts(JSON.parse(JSON.stringify(parts))), splitMessageParts(parts))
})

test('late commentary classification removes provisional text from the body', () => {
  let parts = updateMessageParts([], { type: 'text_delta', message_id: 'p', delta: '稍等' })
  parts = updateMessageParts(parts, { type: 'message_updated', message_id: 'p', phase: 'commentary', text: '稍等，继续检查' })
  assert.equal(splitMessageParts(parts).text, '')
  assert.equal(splitMessageParts(parts).progress[0].text, '稍等，继续检查')
})

test('missing phase keeps the last message visible and all earlier messages accessible', () => {
  const parts = [
    { id: 'a', phase: null, text: '先检查' },
    { id: 'b', phase: null, text: '旧版答案' },
  ]
  assert.equal(splitMessageParts(parts).text, '旧版答案')
  assert.equal(splitMessageParts(parts).progress[0].text, '先检查')
  assert.equal(splitMessageParts([...parts, { id: 'c', phase: 'final_answer', text: '明确答案' }]).progress.length, 2)
})

test('interruption retains progress and partial answers, including multiple final items', () => {
  const parts = [
    { id: 'p', phase: 'commentary', text: '已读取文件' },
    { id: 'a', phase: 'final_answer', text: '第一段' },
    { id: 'b', phase: 'final_answer', text: '未完成的第二段' },
  ]
  assert.equal(splitMessageParts(parts).text, '第一段\n\n未完成的第二段')
  assert.equal(splitMessageParts(parts).progress.length, 1)
})
