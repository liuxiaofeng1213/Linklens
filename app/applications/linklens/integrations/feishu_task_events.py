"""复用官方飞书长连接；接收线程只持久化通知，不执行 Agent。"""

import logging
import threading

import lark_oapi as lark

_LOGGER = logging.getLogger(__name__)


class FeishuTaskEvents:
    def __init__(self, config, feishu_config, app_token, intake, *, client_factory=lark.ws.Client):
        self.config, self.app_token, self.intake = config, app_token, intake
        self.closed = threading.Event()
        self._callback_lock = threading.Lock()
        handler = (lark.EventDispatcherHandler.builder("", "")
                   .register_p2_drive_file_bitable_record_changed_v1(self.on_event).build())
        self.client = client_factory(
            feishu_config.app_id, feishu_config.app_secret,
            event_handler=handler, domain=feishu_config.base_url, log_level=lark.LogLevel.WARNING,
        )
        self.thread = threading.Thread(target=self._run, name="feishu-task-events", daemon=True)

    def on_event(self, data):
        if self.closed.is_set():
            return
        event = data.event
        if (event is None or event.file_token != self.app_token
                or event.table_id != self.config.task_table_id):
            return
        ids = [action.record_id for action in event.action_list or []
               if action.action in ("record_added", "record_edited")]
        if ids:
            with self._callback_lock:
                if not self.closed.is_set():
                    self.intake.notify(ids)

    def _run(self):
        try:
            self.client.start()
        except Exception as exc:
            _LOGGER.error("飞书长连接退出，待提交补查仍继续运行: type=%s", type(exc).__name__)

    def start(self):
        self.thread.start()
        _LOGGER.info("飞书任务事件接收已启动；以 SDK 连接结果和按钮联调确认实际连通")

    def close(self):
        # SDK 只有阻塞 start，没有公开 stop；守护线程随 Worker 进程退出。
        with self._callback_lock:
            self.closed.set()
