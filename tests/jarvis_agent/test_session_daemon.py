# -*- coding: utf-8 -*-
"""会话实时保存守护进程（SessionDaemon）单元测试。

覆盖：
- 正常退出：守护进程收到 quit 后清理内存，不落盘
- 意外退出：管道 EOF（模拟进程被 kill）时按快照落盘，且可被恢复
- build_snapshot_files 的缩进/编码器映射
"""

import json
import os
import subprocess
import sys
import time

import pytest

from jarvis.jarvis_agent.session_daemon import SessionDaemon
from jarvis.jarvis_agent.session_daemon import _close_inherited_fds
from jarvis.jarvis_agent.session_daemon import build_snapshot_files

pytestmark = pytest.mark.skipif(
    not hasattr(os, "fork"), reason="需要 os.fork（POSIX 平台）"
)


def _wait_for(predicate, timeout: float = 5.0, interval: float = 0.02) -> bool:
    """轮询等待条件成立。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


class TestBuildSnapshotFiles:
    """build_snapshot_files 的映射逻辑。"""

    def test_indent_and_encoder_mapping(self):
        files = [
            ("/tmp/a_saved_session_x_20260101_000000.json", {"messages": []}, None),
            ("/tmp/a_saved_session_x_20260101_000000_commit.json", {"c": 1}, None),
            ("/tmp/a_saved_session_x_20260101_000000_state.json", {"s": 1}, object()),
            ("/tmp/a_saved_session_x_tasklist.json", {"t": 1}, None),
        ]
        plan = build_snapshot_files("ignored", files)
        assert len(plan) == 4
        by_name = {os.path.basename(p["path"]): p for p in plan}
        # 单文件格式：所有文件统一使用 indent=4
        for name, p in by_name.items():
            assert p["indent"] == 4, f"{name} 应使用 indent=4"
        # 仅带 default 编码器的文件使用 SafeEncoder
        assert by_name["a_saved_session_x_20260101_000000_state.json"][
            "use_safe_encoder"
        ]
        assert not by_name["a_saved_session_x_20260101_000000.json"][
            "use_safe_encoder"
        ]


class TestCloseInheritedFds:
    """fork 后关闭继承 fd 的逻辑（防止父子进程争抢同一 listen socket）。"""

    def test_closes_extra_fds_and_keeps_target(self, tmp_path):
        """除 keep 与 0/1/2 外的 fd 都应被关闭。

        必须在独立子进程中执行：``_close_inherited_fds`` 会关闭当前进程
        除 keep/0/1/2 外的全部 fd，直接在 pytest 进程里调用会连带关掉
        pytest 的 capture 管道，导致输出丢失。
        """
        result_file = str(tmp_path / "result.txt")
        script = f"""
import os
from jarvis.jarvis_agent.session_daemon import _close_inherited_fds

keep = os.open(os.devnull, os.O_RDONLY)
extra = [os.open(os.devnull, os.O_RDONLY) for _ in range(3)]
_close_inherited_fds(keep=keep)
ok = True
try:
    os.fstat(keep)
except OSError:
    ok = False
for fd in extra:
    try:
        os.fstat(fd)
        ok = False
    except OSError:
        pass
with open({result_file!r}, "w") as f:
    f.write("OK" if ok else "FAIL")
os._exit(0)
"""
        # 注意：不能用 capture_output=True。守护子进程会继承 stdout/stderr
        # （fd 1/2 按设计保留），pipe 写端不会关闭，subprocess.run 会一直等
        # EOF 直到超时。重定向到 DEVNULL 避免阻塞。
        proc = subprocess.run(
            [sys.executable, "-c", script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=30,
            cwd=os.getcwd(),
        )
        assert proc.returncode == 0
        assert _wait_for(lambda: os.path.exists(result_file)), "结果文件未生成"
        with open(result_file, "r", encoding="utf-8") as f:
            assert f.read() == "OK"

    def test_child_does_not_inherit_parent_socket(self, tmp_path):
        """核心回归：fork 出的守护子进程不应持有父进程的 listen socket。

        复现原缺陷：父进程先创建 listen socket 再启动 SessionDaemon，
        旧实现下子进程会继承该 socket，导致端口被两个进程同时 accept。
        在独立子进程中执行，避免 fork 出的守护进程干扰 pytest 的 stdout。
        """
        result_file = str(tmp_path / "result.txt")
        script = f"""
import os, socket
from jarvis.jarvis_agent.session_daemon import SessionDaemon

srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
srv.bind(("127.0.0.1", 0))
srv.listen(5)
listen_fd = srv.fileno()
parent_target = os.readlink(f"/proc/{{os.getpid()}}/fd/{{listen_fd}}")

daemon = SessionDaemon()
assert daemon.start()
child_pid = daemon._pid
child_fd_dir = f"/proc/{{child_pid}}/fd"

# fork 后父子进程并发执行：子进程要跑完 setsid + _close_inherited_fds
# 才会关闭继承的 socket。这里轮询等待泄漏消失（最多 5 秒），避免竞态。
import time as _time
leaked = []
deadline = _time.time() + 5.0
while _time.time() < deadline:
    leaked = []
    if os.path.isdir(child_fd_dir):
        for name in os.listdir(child_fd_dir):
            try:
                if os.readlink(os.path.join(child_fd_dir, name)) == parent_target:
                    leaked.append(name)
            except OSError:
                continue
    if not leaked:
        break
    _time.sleep(0.02)
daemon.send_quit()
srv.close()
with open({result_file!r}, "w") as f:
    f.write("LEAKED:" + ",".join(leaked) if leaked else "OK")
os._exit(0)
"""
        proc = subprocess.run(
            [sys.executable, "-c", script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=30,
            cwd=os.getcwd(),
        )
        assert proc.returncode == 0
        assert _wait_for(lambda: os.path.exists(result_file)), "结果文件未生成"
        with open(result_file, "r", encoding="utf-8") as f:
            result = f.read()
        assert result == "OK", f"子进程仍持有父进程 listen socket: {result}"


class TestSessionDaemonNormalExit:
    """正常退出：不落盘。"""

    def test_normal_exit_does_not_write(self, tmp_path):
        daemon = SessionDaemon()
        assert daemon.start()
        try:
            session_file = str(tmp_path / "sess_saved_session_agent_20260101_000000.json")
            files = [
                {"path": session_file, "data": {"messages": [{"role": "user"}]},
                 "indent": 4, "use_safe_encoder": False},
            ]
            assert daemon.send_snapshot(files)
            # 正常退出通知
            daemon.send_quit()
            # 给守护进程一点时间；即便落盘也只会写这些文件
            time.sleep(0.3)
            assert not os.path.exists(session_file)
        finally:
            daemon.send_quit()


class TestSessionDaemonCrash:
    """意外退出：EOF 时落盘。"""

    def test_crash_writes_files(self, tmp_path):
        """在独立子进程中运行守护进程，父进程发送快照后直接 _exit 模拟被 kill。"""
        session_file = str(tmp_path / "sess_saved_session_agent_20260101_000000.json")

        script = f"""
import os, time
from jarvis.jarvis_agent.session_daemon import SessionDaemon
d = SessionDaemon()
assert d.start()
files = [
    {{"path": {session_file!r}, "data": {{"messages": [{{"role": "user", "content": "hi"}}],
      "session_meta": {{"commit": {{"current_commit": "abc", "agent_name": "agent"}}}}}},
      "indent": 4, "use_safe_encoder": False}},
]
assert d.send_snapshot(files)
time.sleep(0.3)
# 模拟被 kill：直接 _exit，不发送 quit，管道写端关闭触发守护进程 EOF
os._exit(0)
"""
        proc = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            timeout=30,
            cwd=os.getcwd(),
        )
        assert proc.returncode == 0, proc.stderr

        # 守护进程应在 EOF 后落盘主会话文件（单文件格式）
        assert _wait_for(lambda: os.path.exists(session_file)), "主会话文件未落盘"

        # 内容应可被正常解析（格式与 save_session 一致）
        with open(session_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        assert data["messages"][0]["content"] == "hi"
        assert data["session_meta"]["commit"]["current_commit"] == "abc"


class TestSessionDaemonDisabled:
    """未启动时所有操作应为安全空操作。"""

    def test_operations_noop_when_not_started(self):
        daemon = SessionDaemon()
        assert not daemon.enabled
        assert not daemon.send_snapshot([])
        # 不应抛异常
        daemon.send_quit()
