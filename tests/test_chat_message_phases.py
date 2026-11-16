from types import SimpleNamespace

import pytest
from openai_codex.generated.v2_all import (
    AgentMessageDeltaNotification,
    ItemCompletedNotification,
    ItemStartedNotification,
)

from app.applications.linklens.agents.codex_agent import CodexTurnInterrupted
from app.applications.linklens.schemas import CodexExecutionResult
from app.applications.linklens.services.chat_service import ChatService, _build_visible_messages
from tests.test_chat_service import chat_setup  # noqa: F401 - shared database fixture


@pytest.mark.parametrize('outcome', ['completed', 'cancelled', 'error'])
@pytest.mark.parametrize('known_phase', [True, False])
def test_sdk_message_lifecycle_preserves_identity_and_late_phase(chat_setup, outcome, known_phase):
    owner, conversations, conversation, tmp_path = chat_setup
    events = []

    def executor(**kwargs):
        emit = kwargs['on_event']
        emit(SimpleNamespace(method='turn/started', payload=SimpleNamespace(
            thread_id='thread-1', turn=SimpleNamespace(id='turn-1'))))
        for item_id, phase, text in [
            ('progress', 'commentary', '正在检查资料'),
            ('answer', 'final_answer', '最终结论'),
        ]:
            payload = dict(threadId='thread-1', turnId='turn-1', startedAtMs=1, completedAtMs=2, item=dict(
                type='agentMessage', id=item_id, phase=phase if known_phase else None, text=''))
            emit(SimpleNamespace(method='item/started', payload=ItemStartedNotification.model_validate(payload)))
            emit(SimpleNamespace(method='item/agentMessage/delta', payload=AgentMessageDeltaNotification.model_validate(dict(
                threadId='thread-1', turnId='turn-1', itemId=item_id, delta=text[:2]))))
            if item_id == 'answer' and outcome == 'cancelled':
                raise CodexTurnInterrupted(thread_id='thread-1', turn_id='turn-1')
            if item_id == 'answer' and outcome == 'error':
                raise RuntimeError('test failure')
            payload['item'].update(phase=phase, text=text)
            emit(SimpleNamespace(method='item/completed', payload=ItemCompletedNotification.model_validate(payload)))
        return CodexExecutionResult(thread_id='thread-1', turn_id='turn-1', final_response='最终结论')

    service = ChatService(conversations, executor=executor,
        codex_home_root=tmp_path / 'codex', workspace_root=tmp_path / 'work')
    if outcome == 'error':
        with pytest.raises(RuntimeError, match='test failure'):
            service.send_message(owner=owner, conversation_id=conversation.id, message='分析', on_stream_event=events.append)
    else:
        service.send_message(owner=owner, conversation_id=conversation.id, message='分析', on_stream_event=events.append)
    snapshots = [e for e in events if e.type == 'message_updated' and e.text]
    expected = [('progress', 'commentary', '正在检查资料')]
    if outcome == 'completed':
        expected.append(('answer', 'final_answer', '最终结论'))
    assert [(e.message_id, e.phase, e.text) for e in snapshots] == expected
    deltas = [e for e in events if e.type == 'text_delta']
    assert [e.message_id for e in deltas] == ['progress', 'answer']
    assert [e.phase for e in deltas] == (['commentary', 'final_answer'] if known_phase else [None, None])
    assert events[-1].type == outcome


@pytest.mark.parametrize('parts, expected', [
    ([('commentary', '只有进展')], ''),
    ([(None, '未分类一'), (None, '未分类二')], '未分类二'),
    ([('commentary', '进展'), ('final_answer', '结论一'), ('final_answer', '结论二')], '结论一\n\n结论二'),
    ([('final_answer', '明确答案'), (None, '未知消息')], '明确答案'),
])
def test_history_keeps_all_parts_without_promoting_commentary(parts, expected):
    items = [SimpleNamespace(root=SimpleNamespace(
        id=str(i), type='agentMessage', phase=phase, text=text))
        for i, (phase, text) in enumerate(parts)]
    history = SimpleNamespace(thread=SimpleNamespace(turns=[SimpleNamespace(id='turn', items=items)]))
    messages = _build_visible_messages(history)
    assert len(messages) == 1
    assert messages[0].content == expected
    assert [part.text for part in messages[0].message_parts] == [text for _, text in parts]
