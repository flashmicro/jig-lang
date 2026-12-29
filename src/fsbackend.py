"""可注入文件系统后端：宿主后端走真实 OS，内存后端走字典，供测试隔离。

VM 持有一个 `fs` 后端；默认 HostFS（既有行为不变）。`--test` 逐条用例注入
全新 MemFS，文件读写不碰真实宿主磁盘，用例之间互不污染、结果可复现。

接口约定：不存在/类型不符等错误抛 OSError 子类，由 VM 指令统一转成 `err` 结果。
"""

from __future__ import annotations

import io
import os
import posixpath
import shutil
import tempfile
from typing import Any


def _norm(path: str) -> str:
    n = posixpath.normpath(path)
    if not n.startswith("/"):
        n = "/" + n
    return posixpath.normpath(n)


class HostFS:
    """真实宿主文件系统，行为与 v0.42 及之前一致。"""

    name = "host"

    # -- 读 -----------------------------------------------------------------

    def read_text(self, path: str) -> str:
        with open(path, encoding="utf-8") as f:
            return f.read()

    def read_lines(self, path: str) -> list[str]:
        with open(path, encoding="utf-8") as f:
            text = f.read()
        lines = text.split("\n")
        if lines and lines[-1] == "":
            lines.pop()
        return [ln[:-1] if ln.endswith("\r") else ln for ln in lines]

    def read_bytes(self, path: str) -> bytes:
        with open(path, "rb") as f:
            return f.read()

    def read_text_lossy(self, path: str) -> str:
        with open(path, "rb") as f:
            return f.read().decode("utf-8", errors="ignore")

    def open_read_text(self, path: str):
        return open(path, "r", encoding="utf-8")

    def open_read_bytes(self, path: str):
        return open(path, "rb")

    # -- 写 -----------------------------------------------------------------

    def write_text(self, path: str, content: str) -> None:
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)

    def write_bytes(self, path: str, data: bytes) -> None:
        with open(path, "wb") as f:
            f.write(data)

    def append_text(self, path: str, content: str) -> None:
        with open(path, "a", encoding="utf-8") as f:
            f.write(content)

    def write_atomic(self, path: str, content: str) -> None:
        directory = os.path.dirname(os.path.abspath(path)) or "."
        mode = (os.stat(path).st_mode & 0o7777) if os.path.exists(path) else 0o664
        fd, tmp = tempfile.mkstemp(dir=directory, prefix=".jig-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, mode)
            os.replace(tmp, path)
            dfd = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            raise

    def copy(self, src: str, dst: str) -> None:
        shutil.copyfile(src, dst)

    # -- 目录 / 元数据 -------------------------------------------------------

    def list_dir(self, path: str) -> list[str]:
        return sorted(os.listdir(path))

    def list_dir_rec(self, path: str) -> list[str]:
        if not os.path.isdir(path):
            raise NotADirectoryError(f"不是目录: {path}")
        out: list[str] = []
        for root_dir, dirnames, filenames in os.walk(path, followlinks=False):
            rel = os.path.relpath(root_dir, path)
            for d in dirnames:
                p = d if rel == "." else os.path.join(rel, d)
                out.append(p.replace(os.sep, "/") + "/")
            for f in filenames:
                p = f if rel == "." else os.path.join(rel, f)
                out.append(p.replace(os.sep, "/"))
        return sorted(out)

    def mkdir(self, path: str, parents: bool) -> None:
        if parents:
            os.makedirs(path, exist_ok=True)
        else:
            os.mkdir(path)

    def rmdir(self, path: str) -> None:
        os.rmdir(path)

    def remove(self, path: str) -> None:
        os.remove(path)

    def symlink(self, target: str, link: str) -> None:
        os.symlink(target, link)

    def exists(self, path: str) -> bool:
        return os.path.exists(path)

    def is_file(self, path: str) -> bool:
        return os.path.isfile(path)

    def is_dir(self, path: str) -> bool:
        return os.path.isdir(path)

    def size(self, path: str) -> int:
        return int(os.stat(path).st_size)

    def mtime(self, path: str) -> float:
        return float(os.stat(path).st_mtime)

    def realpath(self, path: str) -> str:
        return os.path.realpath(path)

    def cwd(self) -> str:
        return os.getcwd()

    def lock_acquire(self, path: str):
        import fcntl
        f = open(path, "a", encoding="utf-8")
        fcntl.flock(f, fcntl.LOCK_EX)
        return f

    def lock_release(self, handle: Any) -> None:
        import fcntl
        if handle is None:
            return
        try:
            fcntl.flock(handle, fcntl.LOCK_UN)
        finally:
            handle.close()

class MemFS:
    """内存文件系统：文件内容存 bytes，目录名存集合；不碰真实磁盘。

    面向测试隔离：覆盖读/写/追加/目录/存在性/大小。符号链接、原子替换、
    文件锁、mtime 等宿主专属能力在内存后端抛 OSError，由 VM 转 err 结果。
    """

    name = "mem"

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.dirs: set[str] = {"/"}

    # -- 内部辅助 -----------------------------------------------------------

    def _parent(self, path: str) -> str:
        return posixpath.dirname(_norm(path)) or "/"

    def _ensure_parent(self, path: str) -> None:
        parent = self._parent(path)
        parts = [p for p in parent.split("/") if p]
        cur = "/"
        self.dirs.add(cur)
        for p in parts:
            cur = posixpath.join(cur, p)
            self.dirs.add(cur)

    def _require_file(self, path: str) -> bytes:
        n = _norm(path)
        if n in self.dirs:
            raise IsADirectoryError(f"是目录: {path}")
        if n not in self.files:
            raise FileNotFoundError(f"没有该文件: {path}")
        return self.files[n]

    # -- 读 -----------------------------------------------------------------

    def read_text(self, path: str) -> str:
        return self._require_file(path).decode("utf-8")

    def read_lines(self, path: str) -> list[str]:
        text = self.read_text(path)
        lines = text.split("\n")
        if lines and lines[-1] == "":
            lines.pop()
        return [ln[:-1] if ln.endswith("\r") else ln for ln in lines]

    def read_bytes(self, path: str) -> bytes:
        return self._require_file(path)

    def read_text_lossy(self, path: str) -> str:
        return self._require_file(path).decode("utf-8", errors="ignore")

    def open_read_text(self, path: str):
        return io.StringIO(self.read_text(path))

    def open_read_bytes(self, path: str):
        return io.BytesIO(self._require_file(path))

    # -- 写 -----------------------------------------------------------------

    def write_text(self, path: str, content: str) -> None:
        self._ensure_parent(path)
        self.files[_norm(path)] = content.encode("utf-8")

    def write_bytes(self, path: str, data: bytes) -> None:
        self._ensure_parent(path)
        self.files[_norm(path)] = bytes(data)

    def append_text(self, path: str, content: str) -> None:
        n = _norm(path)
        self._ensure_parent(path)
        existing = self.files.get(n, b"")
        self.files[n] = existing + content.encode("utf-8")

    def write_atomic(self, path: str, content: str) -> None:
        # 内存后端无临时文件/fsync 概念，直接覆盖写即等价语义。
        self.write_text(path, content)

    def copy(self, src: str, dst: str) -> None:
        self.write_bytes(dst, self.read_bytes(src))

    # -- 目录 / 元数据 -------------------------------------------------------

    def list_dir(self, path: str) -> list[str]:
        n = _norm(path)
        if n not in self.dirs:
            raise FileNotFoundError(f"没有该目录: {path}")
        names: set[str] = set()
        prefix = n if n == "/" else n + "/"
        for d in self.dirs:
            if d != n and d.startswith(prefix):
                rest = d[len(prefix):]
                if "/" not in rest:
                    names.add(rest)
        for f in self.files:
            if f.startswith(prefix):
                rest = f[len(prefix):]
                if "/" not in rest:
                    names.add(rest)
        return sorted(names)

    def list_dir_rec(self, path: str) -> list[str]:
        n = _norm(path)
        if n not in self.dirs:
            raise NotADirectoryError(f"不是目录: {path}")
        out: list[str] = []
        prefix = n if n == "/" else n + "/"
        for d in self.dirs:
            if d != n and d.startswith(prefix):
                out.append(d[len(prefix):] + "/")
        for f in self.files:
            if f.startswith(prefix):
                out.append(f[len(prefix):])
        return sorted(out)

    def mkdir(self, path: str, parents: bool) -> None:
        n = _norm(path)
        if n in self.files:
            raise FileExistsError(f"已存在文件: {path}")
        if parents:
            parts = [p for p in n.split("/") if p]
            cur = "/"
            self.dirs.add(cur)
            for p in parts:
                cur = posixpath.join(cur, p)
                self.dirs.add(cur)
        else:
            if self._parent(n) not in self.dirs:
                raise FileNotFoundError(f"父目录不存在: {path}")
            self.dirs.add(n)

    def rmdir(self, path: str) -> None:
        n = _norm(path)
        if n not in self.dirs:
            raise NotADirectoryError(f"不是目录: {path}")
        if any(d != n and d.startswith(n + "/") for d in self.dirs) or \
           any(f.startswith(n + "/") for f in self.files):
            raise OSError(f"目录非空: {path}")
        self.dirs.discard(n)

    def remove(self, path: str) -> None:
        n = _norm(path)
        if n in self.dirs:
            raise IsADirectoryError(f"是目录: {path}")
        if n not in self.files:
            raise FileNotFoundError(f"没有该文件: {path}")
        del self.files[n]

    def symlink(self, target: str, link: str) -> None:
        raise OSError("内存文件系统不支持符号链接")

    def exists(self, path: str) -> bool:
        n = _norm(path)
        return n in self.files or n in self.dirs

    def is_file(self, path: str) -> bool:
        return _norm(path) in self.files

    def is_dir(self, path: str) -> bool:
        return _norm(path) in self.dirs

    def size(self, path: str) -> int:
        return len(self._require_file(path))

    def mtime(self, path: str) -> float:
        raise OSError("内存文件系统不提供修改时间")

    def realpath(self, path: str) -> str:
        return _norm(path)

    def cwd(self) -> str:
        return "/"

    def lock_acquire(self, path: str) -> None:
        return None

    def lock_release(self, handle: Any) -> None:
        return None
