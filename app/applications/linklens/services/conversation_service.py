from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import Select, delete, select, update

from app.applications.linklens.infra.database import Database
from app.applications.linklens.models import Conversation, User


MAX_CONVERSATION_TITLE_LENGTH = 120


class ConversationNotFoundError(LookupError):
    """当前用户不存在指定会话，或者无权访问该会话。"""


class ConversationThreadConflictError(RuntimeError):
    """会话已经绑定到另一个 Codex Thread。"""


class ConversationService:
    """管理 LinkLens 用户与 Codex Thread 的所有权映射。"""

    def __init__(self, database: Database) -> None:
        self.database = database

    def create(self, owner: User) -> Conversation:
        """创建尚未绑定 Codex Thread 的业务会话。"""

        conversation = Conversation(
            id=str(uuid4()),
            owner_user_id=owner.id,
        )

        with self.database.session() as database_session:
            database_session.add(conversation)
            database_session.flush()

        return conversation

    def get_owned(
        self,
        *,
        conversation_id: str,
        owner_user_id: str,
    ) -> Conversation | None:
        """只返回属于指定用户的会话。"""

        with self.database.session() as database_session:
            return database_session.scalar(
                self._owned_query(
                    conversation_id=conversation_id,
                    owner_user_id=owner_user_id,
                )
            )

    def list_owned(
        self,
        owner_user_id: str,
    ) -> list[Conversation]:
        """返回用户拥有的 Thread 映射，由 SDK 补充会话详情。"""

        query = (
            select(Conversation)
            .where(Conversation.owner_user_id == owner_user_id)
            .order_by(Conversation.updated_at.desc())
        )

        with self.database.session() as database_session:
            return list(database_session.scalars(query).all())

    def delete_owned(
        self,
        *,
        conversation_id: str,
        owner_user_id: str,
    ) -> bool:
        """删除当前用户拥有的会话；不存在或无权访问时返回 False。"""

        with self.database.session() as database_session:
            result = database_session.execute(
                delete(Conversation).where(
                    Conversation.id == conversation_id,
                    Conversation.owner_user_id == owner_user_id,
                )
            )
            return result.rowcount > 0

    def touch_owned(
        self,
        *,
        conversation_id: str,
        owner_user_id: str,
    ) -> bool:
        """推进当前用户会话的最近使用时间。"""

        with self.database.session() as database_session:
            result = database_session.execute(
                update(Conversation)
                .where(
                    Conversation.id == conversation_id,
                    Conversation.owner_user_id == owner_user_id,
                )
                .values(updated_at=_utc_now())
            )
            return result.rowcount > 0

    def set_initial_title(
        self,
        *,
        conversation_id: str,
        owner_user_id: str,
        title: str,
    ) -> bool:
        """仅在会话尚无标题时写入首条消息生成的临时标题。"""

        normalized_title = _normalize_title(title)
        with self.database.session() as database_session:
            result = database_session.execute(
                update(Conversation)
                .where(
                    Conversation.id == conversation_id,
                    Conversation.owner_user_id == owner_user_id,
                    Conversation.title.is_(None),
                )
                .values(
                    title=normalized_title,
                    updated_at=_utc_now(),
                )
            )
            return result.rowcount > 0

    def replace_title_if_current(
        self,
        *,
        conversation_id: str,
        owner_user_id: str,
        current_title: str,
        new_title: str,
    ) -> Conversation | None:
        """当前标题仍未变化时，用后台生成结果替换临时标题。"""

        normalized_current_title = _normalize_title(current_title)
        normalized_new_title = _normalize_title(new_title)

        with self.database.session() as database_session:
            result = database_session.execute(
                update(Conversation)
                .where(
                    Conversation.id == conversation_id,
                    Conversation.owner_user_id == owner_user_id,
                    Conversation.title == normalized_current_title,
                )
                .values(
                    title=normalized_new_title,
                    updated_at=_utc_now(),
                )
            )
            if result.rowcount == 0:
                return None

            return database_session.scalar(
                self._owned_query(
                    conversation_id=conversation_id,
                    owner_user_id=owner_user_id,
                )
            )

    def bind_thread(
        self,
        *,
        conversation_id: str,
        owner_user_id: str,
        thread_id: str,
    ) -> Conversation:
        """首次绑定 Codex Thread，并拒绝将会话改绑到其他 Thread。"""

        normalized_thread_id = thread_id.strip()
        if not normalized_thread_id:
            raise ValueError("thread_id 不能为空")

        with self.database.session() as database_session:
            result = database_session.execute(
                update(Conversation)
                .where(
                    Conversation.id == conversation_id,
                    Conversation.owner_user_id == owner_user_id,
                    Conversation.codex_thread_id.is_(None),
                )
            .values(
                codex_thread_id=normalized_thread_id,
                updated_at=_utc_now(),
            )
            )

            conversation = database_session.scalar(
                self._owned_query(
                    conversation_id=conversation_id,
                    owner_user_id=owner_user_id,
                )
            )
            if conversation is None:
                raise ConversationNotFoundError(conversation_id)

            if result.rowcount > 0:
                return conversation
            if conversation.codex_thread_id == normalized_thread_id:
                return conversation

            raise ConversationThreadConflictError(
                "Conversation 已绑定到另一个 Codex Thread"
            )

    @staticmethod
    def _owned_query(
        *,
        conversation_id: str,
        owner_user_id: str,
    ) -> Select[tuple[Conversation]]:
        return select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.owner_user_id == owner_user_id,
        )


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _normalize_title(title: str) -> str:
    normalized_title = title.strip()
    if not normalized_title:
        raise ValueError("title 不能为空")
    return normalized_title[:MAX_CONVERSATION_TITLE_LENGTH]
