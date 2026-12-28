#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI Workbench 个人开发环境入口。

四个子命令共用同一份 Profile 解析与同一次观测：

    plan  = observe + diff，只打印
    apply = plan + 对可执行的 diff 真正写入
    check = plan + 断言 diff 为空 + 额外只读断言
    restore --backup <ts> = 按备份 manifest 逐条回滚（只回滚本入口写过的东西：
            受管块只回滚块本身，新建的文件与链接会被删掉；安装之后又被人改过的
            目标默认跳过并报告，确认后才用 --force）

只用标准库，兼容 Python 3.9（两台开发机与 Mac 的系统 python3 都能跑）。
"""

import argparse
import contextlib
import datetime
import errno
import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PROFILE_DIR = os.path.join(HERE, "profiles")
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
STATE_DIR = os.path.expanduser("~/.ai-workbench/environment")
BACKUP_ROOT = os.path.join(STATE_DIR, "backups")
STATE_PATH = os.path.join(STATE_DIR, "state.json")
MARKER = "ai-workbench:"


# --------------------------------------------------------------------------
# 基础工具
# --------------------------------------------------------------------------

def expand(path):
    return os.path.expanduser(path)


def _is_under(path, root):
    if root == os.path.sep:
        return path.startswith(os.path.sep)
    return path == root or path.startswith(root + os.sep)


def trusted_root_for(path, stop_at=None):
    """返回祖先目录校验的可信根目录。

    $HOME（或其 realpath）下的目标始终以 $HOME 为边界，即使 TMPDIR 指向 $HOME 内部也不提前截断；
    仅对 $HOME 之外的系统临时目录路径使用临时目录根，避免 macOS /var -> /private/var 误报。
    """
    abs_path = os.path.abspath(path)
    if stop_at is not None:
        return os.path.abspath(stop_at)
    home = os.path.abspath(os.path.expanduser("~"))
    real_home = os.path.realpath(home)
    if _is_under(abs_path, home):
        return home
    if _is_under(abs_path, real_home):
        return real_home
    tmp = os.path.abspath(tempfile.gettempdir())
    real_tmp = os.path.realpath(tmp)
    if _is_under(abs_path, tmp):
        return tmp
    if _is_under(abs_path, real_tmp):
        return real_tmp
    return os.path.sep


def symlink_ancestor(path, stop_at=None):
    """返回路径祖先目录链里最接近目标的符号链接，没有则返回 None。"""
    abs_path = os.path.abspath(path)
    root = trusted_root_for(abs_path, stop_at=stop_at)
    current = os.path.dirname(abs_path)
    while current and current != root:
        if os.path.islink(current):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return None


def ensure_no_symlink_ancestor(path, action_desc="写入"):
    bad = symlink_ancestor(path)
    if bad:
        raise RuntimeError("%s 的父目录 %s 是符号链接（-> %s），拒绝%s外部目录"
                           % (path, bad, os.readlink(bad), action_desc))


def ensure_state_boundary(require_backup=True):
    """校验状态目录、安装记录与备份目录均不经由符号链接落盘。"""
    targets = [("状态目录", STATE_DIR), ("安装记录", STATE_PATH)]
    if require_backup:
        targets.append(("备份目录", BACKUP_ROOT))
    for label, target in targets:
        bad = symlink_ancestor(target)
        if bad:
            raise RuntimeError("%s %s 的父目录 %s 是符号链接（-> %s），拒绝写入外部目录"
                               % (label, target, bad, os.readlink(bad)))
        if os.path.islink(target):
            raise RuntimeError("%s %s 是符号链接（-> %s），拒绝写入外部目录"
                               % (label, target, os.readlink(target)))


def _validate_entry_name(name):
    if not name or os.sep in name or name in (".", ".."):
        raise RuntimeError("非法文件名：%s" % name)


@contextlib.contextmanager
def open_safe_dir(dir_path, create=False, mode=0o777, stop_at=None):
    """从可信根目录逐级用 O_NOFOLLOW|O_DIRECTORY 打开目录，返回 (dir_fd, created_dirs)。"""
    abs_dir = os.path.abspath(dir_path)
    root = trusted_root_for(abs_dir, stop_at=stop_at)
    rel = os.path.relpath(abs_dir, root)
    parts = [] if rel == "." else rel.split(os.sep)
    if any(part in ("", ".", "..") for part in parts):
        raise RuntimeError("非法目录路径：%s" % dir_path)
    dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    nofollow_flags = dir_flags | getattr(os, "O_NOFOLLOW", 0)
    try:
        cur_fd = os.open(root, dir_flags)
    except OSError as exc:
        raise RuntimeError("无法打开根目录 %s：%s" % (root, exc))
    created = []
    cur_path = root
    yielded = False
    try:
        for part in parts:
            next_path = os.path.join(cur_path, part)
            try:
                next_fd = os.open(part, nofollow_flags, dir_fd=cur_fd)
            except FileNotFoundError:
                if not create:
                    raise
                made = False
                try:
                    os.mkdir(part, mode, dir_fd=cur_fd)
                    made = True
                except FileExistsError:
                    pass
                try:
                    next_fd = os.open(part, nofollow_flags, dir_fd=cur_fd)
                except OSError as exc:
                    if exc.errno in (errno.ELOOP, errno.ENOTDIR, getattr(errno, "EMLINK", -1)):
                        raise RuntimeError("%s 是符号链接或非目录，拒绝穿透外部目录" % next_path)
                    raise
                if made:
                    created.append(next_path)
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR, getattr(errno, "EMLINK", -1)):
                    if os.path.islink(next_path):
                        raise RuntimeError("%s 是符号链接（-> %s），拒绝穿透外部目录"
                                           % (next_path, os.readlink(next_path)))
                    raise RuntimeError("%s 不是普通目录，拒绝操作" % next_path)
                raise
            os.close(cur_fd)
            cur_fd = next_fd
            cur_path = next_path
        yielded = True
        yield cur_fd, created
    finally:
        if cur_fd is not None:
            try:
                os.close(cur_fd)
            except OSError:
                pass
        if not yielded and created:
            safe_rmdir_empty(reversed(created))


def read_file_in_dir(dir_fd, name):
    """在已校验的目录描述符内以 O_NOFOLLOW 读取普通文件，返回 (bytes, stat_result)。"""
    _validate_entry_name(name)
    fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0), dir_fd=dir_fd)
    with os.fdopen(fd, "rb") as handle:
        st = os.fstat(handle.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise RuntimeError("%s 不是普通文件" % name)
        return handle.read(), st


def _default_file_mode():
    mask = os.umask(0o022)
    os.umask(mask)
    return 0o666 & ~mask


_UNSET = object()


def require_unchanged(dir_fd, name, expected):
    """Recheck the exact input after saving a backup and immediately before replacement."""
    try:
        current, info = read_file_in_dir(dir_fd, name)
        if info.st_nlink != 1:
            raise RuntimeError("refusing to replace a hard link")
    except FileNotFoundError:
        current = None
    if current != expected:
        raise RuntimeError("file changed before replacement")


def atomic_write_in_dir(dir_fd, name, data_bytes, mode=None, allow_replace_symlink=False,
                        prefix=".aiwb-env-", fsync=False, utime_ns=None, expected=_UNSET):
    """在已校验的目录描述符内完成临时文件写入、原子替换和异常清理。"""
    _validate_entry_name(name)
    existing_st = None
    try:
        st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        if stat.S_ISLNK(st.st_mode):
            if not allow_replace_symlink:
                raise RuntimeError("%s 是符号链接，拒绝写入" % name)
        elif not stat.S_ISREG(st.st_mode):
            raise RuntimeError("%s 不是普通文件，拒绝写入" % name)
        else:
            existing_st = st
    except FileNotFoundError:
        pass
    if mode is not None:
        target_mode = mode
    elif existing_st is not None:
        target_mode = stat.S_IMODE(existing_st.st_mode)
    else:
        target_mode = _default_file_mode()
    tmp_name = None
    tmp_fd = None
    for _ in range(32):
        candidate = "%s%s.tmp" % (prefix, os.urandom(6).hex())
        try:
            tmp_fd = os.open(
                candidate,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                0o600,
                dir_fd=dir_fd,
            )
            tmp_name = candidate
            break
        except FileExistsError:
            continue
    if tmp_fd is None:
        raise RuntimeError("无法在受管目录中创建临时文件")
    replaced = False
    try:
        os.fchmod(tmp_fd, target_mode)
        with os.fdopen(tmp_fd, "wb") as handle:
            tmp_fd = None
            handle.write(data_bytes)
            handle.flush()
            if fsync:
                os.fsync(handle.fileno())
        if utime_ns is not None:
            try:
                os.utime(tmp_name, ns=utime_ns, dir_fd=dir_fd, follow_symlinks=False)
            except (NotImplementedError, OSError):
                pass
        if not allow_replace_symlink:
            try:
                st_now = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
                if stat.S_ISLNK(st_now.st_mode):
                    raise RuntimeError("%s 在写入前变成符号链接，拒绝覆盖" % name)
            except FileNotFoundError:
                pass
        if expected is not _UNSET:
            require_unchanged(dir_fd, name, expected)
        os.replace(tmp_name, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        replaced = True
    finally:
        if tmp_fd is not None:
            try:
                os.close(tmp_fd)
            except OSError:
                pass
        if tmp_name is not None and not replaced:
            try:
                os.unlink(tmp_name, dir_fd=dir_fd)
            except OSError:
                pass


def safe_unlink_in_dir(dir_fd, name, display_path=None, expect_symlink=None):
    """在已校验的目录描述符内删除目标文件或符号链接。"""
    _validate_entry_name(name)
    label = display_path or name
    st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    is_link = stat.S_ISLNK(st.st_mode)
    if expect_symlink is True and not is_link:
        raise RuntimeError("%s 已不是符号链接，拒绝按链接删除" % label)
    if expect_symlink is False and is_link:
        raise RuntimeError("%s 是符号链接，拒绝删除" % label)
    os.unlink(name, dir_fd=dir_fd)


def safe_unlink(path, expect_symlink=None):
    """通过已校验的父目录描述符删除目标文件或符号链接。"""
    abs_path = os.path.abspath(path)
    parent = os.path.dirname(abs_path)
    name = os.path.basename(abs_path)
    with open_safe_dir(parent, create=False) as (dir_fd, _):
        safe_unlink_in_dir(dir_fd, name, display_path=path, expect_symlink=expect_symlink)


def safe_symlink_in_dir(dir_fd, name, target, display_path=None, allow_replace_file=False):
    """在已校验的目录描述符内原子写入符号链接。"""
    _validate_entry_name(name)
    label = display_path or name
    try:
        st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        if stat.S_ISDIR(st.st_mode):
            raise RuntimeError("%s 已存在且是目录，拒绝覆盖" % label)
        if not stat.S_ISLNK(st.st_mode) and not (allow_replace_file and stat.S_ISREG(st.st_mode)):
            raise RuntimeError("%s 已存在且不是符号链接，拒绝覆盖" % label)
    except FileNotFoundError:
        pass
    tmp_name = None
    for _ in range(32):
        candidate = ".aiwb-link-%s.tmp" % os.urandom(6).hex()
        try:
            os.symlink(target, candidate, dir_fd=dir_fd)
            tmp_name = candidate
            break
        except FileExistsError:
            continue
    if tmp_name is None:
        raise RuntimeError("无法在受管目录中创建临时符号链接")
    replaced = False
    try:
        os.replace(tmp_name, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        replaced = True
    finally:
        if not replaced:
            try:
                os.unlink(tmp_name, dir_fd=dir_fd)
            except OSError:
                pass


def safe_symlink(target, link_path, allow_replace_file=False):
    """通过已校验的父目录描述符原子写入符号链接，返回新建目录列表。"""
    abs_link = os.path.abspath(link_path)
    parent = os.path.dirname(abs_link)
    name = os.path.basename(abs_link)
    created_dirs = []
    wrote = False
    try:
        with open_safe_dir(parent, create=True) as (dir_fd, created_dirs):
            safe_symlink_in_dir(dir_fd, name, target, display_path=link_path,
                                allow_replace_file=allow_replace_file)
            wrote = True
    finally:
        if not wrote and created_dirs:
            safe_rmdir_empty(reversed(created_dirs))
    return created_dirs


def safe_rmdir_empty(paths, log=None):
    """按给定顺序（通常由内向外）通过父目录描述符删除仍为空的真实目录。"""
    for dpath in paths:
        abs_dir = os.path.abspath(dpath)
        parent = os.path.dirname(abs_dir)
        name = os.path.basename(abs_dir)
        try:
            with open_safe_dir(parent, create=False) as (parent_fd, _):
                st = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
                if not stat.S_ISDIR(st.st_mode):
                    continue
                os.rmdir(name, dir_fd=parent_fd)
                if log:
                    log("    连同本入口新建的空目录一起删除：%s" % dpath)
        except (FileNotFoundError, RuntimeError):
            continue
        except OSError as exc:
            if exc.errno in (errno.ENOTEMPTY, errno.EEXIST, errno.ENOENT):
                continue
            raise


def symlink_subdirs(root):
    found = []
    for dirpath, dirnames, _filenames in os.walk(root):
        for dirname in sorted(dirnames):
            candidate = os.path.join(dirpath, dirname)
            if os.path.islink(candidate):
                found.append(os.path.relpath(candidate, root))
    return found


def read_text(path):
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def utc_stamp():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def utc_iso(epoch=None):
    when = (datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc)
            if epoch is not None else datetime.datetime.now(datetime.timezone.utc))
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def die(message):
    sys.stderr.write("错误：%s\n" % message)
    raise SystemExit(2)


def first_line(text):
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()
    return "(无输出)"


def version_tuple(text):
    return tuple(int(part) for part in re.findall(r"\d+", text or "")[:3])


# --------------------------------------------------------------------------
# 安装记录与备份
# --------------------------------------------------------------------------

def load_state():
    try:
        return json.loads(read_text(STATE_PATH))
    except (IOError, OSError, ValueError):
        return {"components": {}}


def save_state(state):
    ensure_state_boundary(require_backup=False)
    payload = (json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    with open_safe_dir(STATE_DIR, create=True) as (dir_fd, _):
        atomic_write_in_dir(
            dir_fd, os.path.basename(STATE_PATH), payload,
            allow_replace_symlink=False, prefix=".aiwb-state-",
        )


MANIFEST_VERSION = 2


class Backup(object):
    """一次运行一个备份目录，第一次真正写文件时才创建。

    manifest v2 记录受管写入，少记一类 restore 就撤不干净：

        file          普通文件：被替换（existed=true）、被新建（existed=false）
                      或被删除（existed=true 且写入后不存在）
        config_block  只动受管块的文件：额外记块的旧正文与插入方式，
                      restore 因此只回滚块本身，块外内容一个字都不碰
        symlink       符号链接：记链接指向而不是 copy2（copy2 会跟随链接）
        json_hook     Claude JSON 中单条 hook 注册；只回滚受管条目

    每条在写入完成后由 mark_written() 回填「安装后应有的样子」，
    restore 靠它区分「原样未动」与「安装后又被人改过」。
    """

    def __init__(self):
        self.dir = None
        self.entries = []

    def _ensure_dir(self):
        if self.dir is None:
            ensure_state_boundary(require_backup=True)
            # 同一秒内跑两次（回归脚本、连着两条 apply）不能撞名，撞了就崩在半路。
            stamp = utc_stamp()
            with open_safe_dir(BACKUP_ROOT, create=True) as (root_fd, _):
                candidate_name = stamp
                serial = 1
                while True:
                    try:
                        os.mkdir(candidate_name, 0o700, dir_fd=root_fd)
                        self.dir = os.path.join(BACKUP_ROOT, candidate_name)
                        break
                    except FileExistsError:
                        candidate_name = "%s-%d" % (stamp, serial)
                        serial += 1
        return self.dir

    def _flush(self):
        ensure_state_boundary(require_backup=True)
        payload = (json.dumps({"version": MANIFEST_VERSION, "created_at": utc_iso(),
                               "entries": self.entries}, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        with open_safe_dir(self.dir, create=False) as (dir_fd, _):
            atomic_write_in_dir(
                dir_fd, "manifest.json", payload,
                allow_replace_symlink=False, prefix=".aiwb-manifest-",
            )

    def save(self, path, component=None, kind="file", block=None, created_dir=None,
             created_dirs=None, state_before=None, backup_mode=None, src_dir_fd=None, transition=None):
        """写入前登记现状。路径不存在也要登记 —— 首装的撤销全靠这条。

        `state_before` 记的是「这次写入之前，安装记录里关于它的那条」：
        更新的回滚要把上一版记录放回去，不能一律销号（销了就变成「不是本入口装的」）。
        """
        self._ensure_dir()
        abs_path = os.path.abspath(path)
        parent = os.path.dirname(abs_path)
        name = os.path.basename(abs_path)
        if src_dir_fd is None:
            ensure_no_symlink_ancestor(abs_path, "备份")
        entry = {
            "component": component,
            "kind": kind,
            "original_path": path,
            "existed": False,
            "backup_file": None,
            "sha256": None,
            "mtime": None,
            "link_target": None,
            "created_dir": created_dir,
            "created_dirs": list(created_dirs) if created_dirs else ([created_dir] if created_dir else []),
            "block": block,
            "sha256_after_apply": None,
            "link_after": None,
            "state_before": state_before or {},
        }
        raw_bytes = None
        src_st = None

        def _inspect(dir_fd):
            nonlocal raw_bytes, src_st
            st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
            entry["existed"] = True
            if stat.S_ISLNK(st.st_mode):
                entry["kind"] = "symlink"
                entry["link_target"] = os.readlink(name, dir_fd=dir_fd)
            else:
                raw_bytes, src_st = read_file_in_dir(dir_fd, name)

        try:
            if src_dir_fd is not None:
                _inspect(src_dir_fd)
            else:
                with open_safe_dir(parent, create=False) as (fd, _):
                    _inspect(fd)
        except FileNotFoundError:
            entry["existed"] = False
        if transition is not None:
            # A journaled block has a known result. Persist a complete v2 entry
            # in one pass so an interrupted batch remains usable.
            before, after = transition
            if raw_bytes != before or entry["kind"] != kind:
                raise RuntimeError("file changed before backup")
            entry["sha256_after_apply"] = hashlib.sha256(after).hexdigest()
        if raw_bytes is not None:
            flat = "%03d_%s" % (len(self.entries), path.lstrip("/").replace("/", "_"))
            target_mode = backup_mode if backup_mode is not None else stat.S_IMODE(src_st.st_mode)
            with open_safe_dir(self.dir, create=False) as (bdir_fd, _):
                atomic_write_in_dir(
                    bdir_fd, flat, raw_bytes, mode=target_mode,
                    allow_replace_symlink=False, prefix=".aiwb-bak-",
                    utime_ns=(src_st.st_atime_ns, src_st.st_mtime_ns),
                )
            entry["backup_file"] = flat
            entry["sha256"] = hashlib.sha256(raw_bytes).hexdigest()
            entry["mtime"] = utc_iso(src_st.st_mtime)
        self.entries.append(entry)
        self._flush()
        return entry

    def mark_written(self, entry, src_dir_fd=None):
        abs_path = os.path.abspath(entry["original_path"])
        parent = os.path.dirname(abs_path)
        name = os.path.basename(abs_path)

        def _record(dir_fd):
            st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
            if stat.S_ISLNK(st.st_mode):
                entry["link_after"] = os.readlink(name, dir_fd=dir_fd)
            elif stat.S_ISREG(st.st_mode):
                raw_bytes, _ = read_file_in_dir(dir_fd, name)
                entry["sha256_after_apply"] = hashlib.sha256(raw_bytes).hexdigest()
                if entry.get("block"):
                    entry["block"]["applied_body"] = extract_block(
                        raw_bytes.decode("utf-8"), entry["block"]["begin"], entry["block"]["end"])

        try:
            if src_dir_fd is not None:
                _record(src_dir_fd)
            else:
                with open_safe_dir(parent, create=False) as (dir_fd, _):
                    _record(dir_fd)
        except FileNotFoundError:
            pass
        self._flush()
        return entry


# --------------------------------------------------------------------------
# 命令执行：Profile 里写的命令一律在登录 shell 里跑，PATH 与用户一致
# --------------------------------------------------------------------------

def run_shell(shell, flag, script, cwd=None, timeout=900):
    proc = subprocess.Popen([shell, flag, script], cwd=cwd,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out, _ = proc.communicate(timeout=timeout)
    return proc.returncode, out.decode("utf-8", "replace")


def split_markers(text):
    """解析批处理输出里的 '##<id>' 分节。"""
    sections = {}
    current = None
    for line in text.splitlines():
        if line.startswith("##"):
            current = line[2:].strip()
            sections[current] = []
        elif current is not None:
            sections[current].append(line)
    return dict((key, "\n".join(value).strip()) for key, value in sections.items())


# --------------------------------------------------------------------------
# 计划：一次观测的三种投影共用它
# --------------------------------------------------------------------------

class Plan(object):
    def __init__(self):
        self.changes = []   # (cid, summary, action)  —— apply 能执行
        self.blocked = []   # (cid, summary)          —— 需要人处理，check 判红
        self.notes = []     # (cid, text)             —— 只报告
        self.obs = []       # (cid, [lines])          —— 观测明细

    def observe(self, cid, lines):
        self.obs.append((cid, lines))

    def change(self, cid, summary, action):
        self.changes.append((cid, summary, action))

    def block(self, cid, summary):
        self.blocked.append((cid, summary))

    def note(self, cid, text):
        self.notes.append((cid, text))


class Context(object):
    def __init__(self, profile, profile_name, *, state=None):
        self.profile = profile
        self.name = profile_name
        self.shell = profile.get("shell", "/bin/sh")
        self.state = load_state() if state is None else state
        self.backup = Backup()
        self.resolved = {}
        self.versions = {}
        self.skill_names = None
        self.planned_ids = set()
        self.claude_settings_expected = {}
        self.force = False  # --force：明知目标不是本入口装的，仍接管（覆盖前照常备份）

    def login(self, script, cwd=None):
        return run_shell(self.shell, "-lc", script, cwd=cwd)

    def record(self, cid, entry):
        entry["applied_at"] = utc_iso()
        entry["backup_dir"] = self.backup.dir
        self.state.setdefault("components", {})[cid] = entry

    def backup_save(self, path, component=None, state_keys=None, **kwargs):
        """备份 + 把这次写入之前的安装记录一起存进 manifest。

        `state_keys` 缺省就是 component 自己；历史副本清理那种「manifest 里的名字
        不等于安装记录里的名字」的场景显式传进来。
        """
        components = self.state.get("components", {})
        before = {}
        for key in (state_keys if state_keys is not None else [component]):
            if key in components:
                before[key] = dict(components[key])
        return self.backup.save(path, component=component, state_before=before, **kwargs)

    def declared_skill_dirs(self):
        out = []
        for client, spec in sorted(self.profile.get("clients", {}).items()):
            if spec.get("skills_dir"):
                out.append((client, expand(spec["skills_dir"])))
        return out

    def skill_available(self, name):
        """依赖判定：在本机任一已声明的 Skill 目录里能发现即算满足。"""
        if self.skill_names is None:
            names = set()
            for _client, path in self.declared_skill_dirs():
                if os.path.isdir(path):
                    for entry in os.listdir(path):
                        if os.path.isfile(os.path.join(path, entry, "SKILL.md")):
                            names.add(entry)
            self.skill_names = names
        return name in self.skill_names


# --------------------------------------------------------------------------
# 组件类型 1：config_block
# --------------------------------------------------------------------------

def block_markers(comp):
    prefix = comp.get("comment_prefix", "#")
    return ("%s %s%s BEGIN" % (prefix, MARKER, comp["id"]),
            "%s %s%s END" % (prefix, MARKER, comp["id"]))


def extract_block(text, begin, end):
    lines = text.splitlines()
    if begin not in lines:
        return None
    start = lines.index(begin)
    tail = lines[start + 1:]
    if end not in tail:
        return None
    return "\n".join(tail[:tail.index(end)])


def write_block(path, begin, end, body, insert_before_re, ctx, component, *,
                verify=None, journal=None):
    abs_path = os.path.abspath(path)
    parent = os.path.dirname(abs_path)
    name = os.path.basename(abs_path)
    ensure_no_symlink_ancestor(abs_path, "写入")
    if os.path.islink(abs_path):
        raise RuntimeError("%s 是符号链接（-> %s），拒绝顺着链接改写外部文件" % (path, os.readlink(abs_path)))
    created_dirs = []
    wrote = False
    try:
        with open_safe_dir(parent, create=True) as (dir_fd, created_dirs):
            try:
                st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
                if stat.S_ISLNK(st.st_mode):
                    raise RuntimeError("%s 是符号链接（-> %s），拒绝顺着链接改写外部文件"
                                       % (path, os.readlink(name, dir_fd=dir_fd)))
                if not stat.S_ISREG(st.st_mode):
                    raise RuntimeError("%s 不是普通文件，拒绝写入" % path)
                raw_bytes, _ = read_file_in_dir(dir_fd, name)
                original = raw_bytes.decode("utf-8")
            except FileNotFoundError:
                raw_bytes = None
                original = None
            if verify:
                reason = verify(original)
                if reason:
                    raise RuntimeError(reason)
            text = original or ""
            lines = text.splitlines()
            raw_lines = text.splitlines(keepends=True)
            previous_body = extract_block("\n".join(lines), begin, end)
            newline = "\r\n" if "\r\n" in text else "\n"
            block = newline.join([begin, *body.split("\n"), end]) + newline
            inserted_blank_after = False
            if begin in lines and end in lines[lines.index(begin) + 1:]:
                start = lines.index(begin)
                stop = lines.index(end, start + 1)
                raw_lines[start:stop + 1] = [block]
            elif insert_before_re:
                pattern = re.compile(insert_before_re)
                hit = None
                for index, line in enumerate(lines):
                    if pattern.search(line):
                        hit = index
                        break
                if hit is None:
                    # 宁可失败也不要插错位置：dev-a 的守卫位置决定这个块有没有效果。
                    raise RuntimeError("insert_before_re %r 在 %s 里没有命中，拒绝盲插" % (insert_before_re, path))
                raw_lines[hit:hit] = [block, newline]
                inserted_blank_after = True
            else:
                if text and not text.endswith(("\n", "\r")):
                    raw_lines.append(newline)
                if not journal and lines and lines[-1].strip():
                    raw_lines.append(newline)
                raw_lines.append(block)
            updated = "".join(raw_lines).encode("utf-8")
            entry = ctx.backup_save(
                path, component=component, kind="config_block",
                created_dir=(created_dirs[-1] if created_dirs else None),
                created_dirs=created_dirs,
                block={"begin": begin, "end": end,
                       "previous_body": previous_body,
                       "inserted_blank_after": inserted_blank_after,
                       "applied_body": body if journal else None},
                src_dir_fd=dir_fd, transition=(raw_bytes, updated) if journal else None,
            )
            with journal(entry, updated) if journal else contextlib.nullcontext():
                atomic_write_in_dir(
                    dir_fd, name, updated, expected=raw_bytes if journal else _UNSET,
                    allow_replace_symlink=False, prefix=".aiwb-env-",
                )
                wrote = True
            if not journal:
                ctx.backup.mark_written(entry, src_dir_fd=dir_fd)
    finally:
        if not wrote and created_dirs:
            safe_rmdir_empty(reversed(created_dirs))


def overwrite_guard(ctx, cid, path, actual):
    """写入前先证明「现在这份就是我上次留下的那份」，否则一律停手。

    config_block 与 skill 共用同一条规则，只是「当前内容」取法不同：
    安装记录里没有它 → 不是本入口装的，是别人的东西；
    记录对不上 → 安装之后有人改过。两种情况都不覆盖，交给人决定。
    """
    recorded = ctx.state.get("components", {}).get(cid, {}).get("sha256_after_apply")
    if recorded is None:
        return "%s 已存在，但安装记录里没有它（不是本入口装的），不覆盖" % path
    if recorded != sha256_text(actual):
        return "%s 与安装记录不一致（安装后被改过），不覆盖" % path
    return None


def guarded(ctx, plan, cid, path, actual):
    """overwrite_guard 的带逃生口版本：--force 时降级为一条提示。

    没有逃生口的话，任何「装机前就已存在同名文件」的机器都会永久卡在 blocked：
    入口既不肯覆盖，也没有别的接管路径。--force 仍走完整备份，restore 撤得回去。
    """
    reason = overwrite_guard(ctx, cid, path, actual)
    if reason and ctx.force:
        plan.note(cid, "--force 接管：%s（覆盖前仍会备份）" % reason)
        return None
    return reason


def plan_config_block(comp, ctx, plan, *, verify=None, journal=None):
    cid = comp["id"]
    path = expand(comp["path"])
    begin, end = block_markers(comp)
    desired = "\n".join(comp["body"])
    bad_parent = symlink_ancestor(path)
    if bad_parent:
        plan.observe(cid, [
            "文件：%s（父目录是符号链接 %s -> %s）" % (path, bad_parent, os.readlink(bad_parent)),
            "为什么受管：%s" % comp.get("why", "(未写)"),
        ])
        plan.block(cid, "%s 的父目录 %s 是符号链接（-> %s），拒绝穿透外部目录（--force 也不接管）"
                   % (path, bad_parent, os.readlink(bad_parent)))
        return
    if os.path.islink(path):
        plan.observe(cid, [
            "文件：%s（符号链接 -> %s）" % (path, os.readlink(path)),
            "为什么受管：%s" % comp.get("why", "(未写)"),
        ])
        plan.block(cid, "%s 是符号链接（-> %s），受管块不顺着链接改写外部文件（--force 也不接管）"
                   % (path, os.readlink(path)))
        return
    if verify:
        try:
            with open_safe_dir(os.path.dirname(path)) as (fd, _):
                raw, _ = read_file_in_dir(fd, os.path.basename(path))
                text = raw.decode("utf-8")
        except FileNotFoundError:
            text = None
        reason = verify(text)
        if reason:
            plan.block(cid, reason)
            return
    else:
        text = read_text(path) if os.path.isfile(path) else ""
    current = extract_block(text or "", begin, end)
    plan.observe(cid, [
        "文件：%s%s" % (path, "" if os.path.isfile(path) else "（不存在）"),
        "受管块：%s" % ("存在" if current is not None else "缺失"),
        "owner=%s" % comp.get("owner", "ai-workbench") if verify else "为什么受管：%s" % comp.get("why", "(未写)"),
    ])
    if current is not None and current == desired:
        plan.note(cid, "受管块已是目标形态")
        return
    if current is not None:
        reason = guarded(ctx, plan, cid, path, current)
        if reason:
            plan.block(cid, reason)
            return
        summary = "更新受管块 → %s" % path
    else:
        where = ("插入到 /%s/ 匹配的首行之前" % comp["insert_before_re"]
                 if comp.get("insert_before_re") else "追加到文件末尾")
        summary = "写入受管块 → %s（%s）" % (path, where)

    def action():
        write_block(path, begin, end, desired, comp.get("insert_before_re"), ctx, cid,
                    verify=verify, journal=journal)
        if not journal:
            ctx.record(cid, {"path": path, "sha256_after_apply": sha256_text(desired),
                             "version": None, "owner": comp.get("owner", "ai-workbench")})

    plan.change(cid, summary, action)


# --------------------------------------------------------------------------
# 组件类型 2：tool
# --------------------------------------------------------------------------

def probe_tools(ctx, tools):
    """双 shell 上下文各跑一次批处理解析，再在登录 shell 里批量取版本。"""
    if not tools:
        return
    resolve = "".join("printf '##%s\\n'; command -v %s 2>/dev/null || true\n"
                      % (t["id"], shlex.quote(t["bin"])) for t in tools)
    _rc, login_out = run_shell(ctx.shell, "-lc", resolve)
    _rc, plain_out = run_shell(ctx.shell, "-c", resolve)
    login = split_markers(login_out)
    plain = split_markers(plain_out)
    for tool in tools:
        ctx.resolved[tool["id"]] = {
            "login": first_line(login.get(tool["id"], "")).replace("(无输出)", ""),
            "plain": first_line(plain.get(tool["id"], "")).replace("(无输出)", ""),
        }
    versions = "".join("printf '##%s\\n'; { %s ; } 2>&1 | head -n 3\n"
                       % (t["id"], t["version_cmd"]) for t in tools if t.get("version_cmd"))
    if versions:
        _rc, out = run_shell(ctx.shell, "-lc", versions)
        ctx.versions.update(split_markers(out))


def find_on_disk(ctx, name):
    """PATH 解析失败时，看 Profile 声明的用户 bin 目录里是否真有这个可执行文件。

    「未安装」与「当前 shell 不可见」是两个相反的结论（dev-a 就是后者），
    ADR 要求严格区分。目录由 Profile 的 user_bin_dirs 声明，代码里不写机器路径。
    """
    for raw in ctx.profile.get("user_bin_dirs", []):
        candidate = os.path.join(expand(raw), name)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def plan_tool(comp, ctx, plan):
    cid = comp["id"]
    resolved = ctx.resolved.get(cid, {})
    login = resolved.get("login", "")
    plain = resolved.get("plain", "")
    output = ctx.versions.get(cid, "")
    version = None
    if comp.get("version_re"):
        match = re.search(comp["version_re"], output)
        if match:
            version = match.group(1) if match.groups() else match.group(0)
    lines = [
        "bin：%s%s" % (comp["bin"], "（显式路径，绕开 PATH 优先级）" if comp.get("explicit_path") else ""),
        "owner：%s（required=%s）" % (comp["owner"], bool(comp.get("required"))),
        "登录 shell（%s -lc）：%s" % (ctx.shell, login or "未找到"),
        "非交互 shell（%s -c）：%s" % (ctx.shell, plain or "未找到"),
        "版本：%s ← %s" % (version or "未取到", first_line(output)),
    ]
    if comp.get("note"):
        lines.append("note：%s" % comp["note"])

    def reprobe_version():
        """装完 / 升完再问一次机器，不拿计划当结果。"""
        if not comp.get("version_cmd"):
            return None, ""
        rc, text = ctx.login(comp["version_cmd"])
        if rc != 0:
            raise RuntimeError("%s 操作后版本命令失败（rc=%d）" % (cid, rc))
        if comp.get("version_re"):
            hit = re.search(comp["version_re"], text)
            if hit:
                return (hit.group(1) if hit.groups() else hit.group(0)), text
        return first_line(text), text

    def run_channel(cmd, kind):
        def action():
            code, out = ctx.login(cmd)
            sys.stdout.write(out)
            if code != 0:
                raise RuntimeError("%s 失败（rc=%d）：%s" % (kind, code, cmd))
            seen, _ = ctx.login("command -v %s" % shlex.quote(comp["bin"]))
            if seen != 0 and not comp.get("explicit_path"):
                raise RuntimeError("%s 跑完了，但登录 shell 仍解析不到 %s" % (kind, comp["bin"]))
            after, after_output = reprobe_version()
            if comp.get("identity_re") and not re.search(comp["identity_re"], after_output, re.M):
                raise RuntimeError("%s 后身份断言失败：identity_re=%r 未命中版本输出 %r"
                                   % (kind, comp["identity_re"], first_line(after_output)))
            if comp.get("min_version") and after and version_tuple(after) \
                    and version_tuple(after) < version_tuple(comp["min_version"]):
                raise RuntimeError("%s 后仍是 %s，没达到 min_version %s：这个渠道无效，别重复跑"
                                   % (kind, after, comp["min_version"]))
            ctx.record(cid, {"path": login or comp["bin"], "sha256_after_apply": None,
                             "version": after, "owner": comp["owner"]})
        return action

    def install_action(cmd):
        return run_channel(cmd, "install_cmd")

    if not login and not plain:
        on_disk = None if comp.get("explicit_path") else find_on_disk(ctx, comp["bin"])
        if on_disk:
            lines.append("结论：已安装于 %s，但两种 shell 都解析不到 —— 是 PATH 入口问题，不是缺软件" % on_disk)
            plan.observe(cid, lines)
            plan.block(cid, "已安装（%s）但登录 shell 与非交互 shell 都不可见："
                            "等受管 PATH 块生效后重跑，不要再装第二份" % on_disk)
            return
        lines.append("结论：未安装")
        plan.observe(cid, lines)
        via = comp.get("install_via")
        if comp.get("install_cmd"):
            plan.change(cid, "安装 %s：%s" % (cid, comp["install_cmd"]), install_action(comp["install_cmd"]))
        elif via and via in ctx.planned_ids:
            plan.note(cid, "缺失：安装渠道是组件 %s，本次计划已包含它，由它负责装" % via)
        elif via:
            plan.block(cid, "缺失：安装渠道是组件 %s，但本次运行没有包含该组件（--only 把它挡在外面了）" % via)
        elif comp.get("required"):
            plan.block(cid, "必需工具缺失，且 Profile 未登记已验证的安装渠道，需要人工处理")
        else:
            plan.note(cid, "可选工具未安装：按项目需要再装，不因为另一台机器有就装")
        return

    if bool(login) != bool(plain):
        plan.block(cid, "只在一种 shell 上下文可见（登录=%s / 非交互=%s）" % (login or "无", plain or "无"))
    if comp.get("identity_re") and not re.search(comp["identity_re"], output, re.M):
        plan.block(cid, "身份断言失败：identity_re=%r 未命中版本输出 %r" % (comp["identity_re"], first_line(output)))
    else:
        lines.append("身份断言：%s ✓" % comp.get("identity_re", "(未声明)"))
    if comp.get("min_version"):
        if not version:
            plan.block(cid, "声明了 min_version %s，却取不到版本号：先修 version_cmd/version_re" % comp["min_version"])
        elif version_tuple(version) < version_tuple(comp["min_version"]):
            if comp.get("update_cmd"):
                plan.change(cid, "更新 %s：%s → ≥ %s（%s）"
                            % (cid, version, comp["min_version"], comp["update_cmd"]),
                            run_channel(comp["update_cmd"], "update_cmd"))
            elif comp.get("required"):
                plan.block(cid, "版本 %s 低于 min_version %s，且 Profile 未登记已验证的更新渠道"
                           % (version, comp["min_version"]))
            else:
                plan.note(cid, "可选工具版本 %s 低于 min_version %s，且没有已验证的更新渠道"
                          % (version, comp["min_version"]))
    if comp.get("origin_cmd"):
        _rc, origin = ctx.login(comp["origin_cmd"])
        origin = origin.strip()
        lines.append("origin：%s" % (first_line(origin)))
        if comp.get("origin_must_not_match") and re.search(comp["origin_must_not_match"], origin):
            summary = "来源命中禁止模式 %r，重装到稳定路径：%s" % (comp["origin_must_not_match"], comp.get("install_cmd"))
            if comp.get("install_cmd"):
                plan.change(cid, summary, install_action(comp["install_cmd"]))
            else:
                plan.block(cid, summary)
    plan.observe(cid, lines)


# --------------------------------------------------------------------------
# 组件类型 3：skill（完整 SKILL.md 真源；兼容历史分离 frontmatter）
# --------------------------------------------------------------------------

def render_skill(frontmatter, body):
    """Inline sources are copied verbatim; legacy split sources still compose."""
    if frontmatter is None:
        data, error = parse_frontmatter_text(body)
        if error or not data.get("name") or not data.get("description"):
            raise ValueError(error or "frontmatter 必须包含非空 name 和 description")
        return body
    if body.lstrip().startswith("---\n"):
        raise ValueError("SKILL.md 已含 frontmatter，不能再叠加客户端 frontmatter")
    return frontmatter.rstrip("\n") + "\n\n" + body.lstrip("\n")


def plan_managed_file(ctx, plan, lines, label, sub, path, desired, version, summary):
    """一个受管文件的三段式：观测 → 归属证明 → 写入计划。SKILL.md 与附带文件共用。"""
    bad_parent = symlink_ancestor(path)
    if bad_parent:
        lines.append("%s：%s 父目录是符号链接（%s -> %s），拒绝越界"
                     % (label, path, bad_parent, os.readlink(bad_parent)))
        plan.block(sub, "%s 的父目录 %s 是符号链接（-> %s），拒绝穿透外部目录（--force 也不接管）"
                   % (path, bad_parent, os.readlink(bad_parent)))
        return False
    link = os.path.islink(path)
    actual = None if link else (read_text(path) if os.path.isfile(path) else None)
    lines.append("%s：%s %s" % (label, path,
                               ("符号链接 -> %s" % os.readlink(path)) if link else
                               ("一致" if actual == desired else
                                ("待更新" if actual is not None else "待安装"))))
    if not link and actual == desired:
        return True
    # 与 config_block 同一条规则：目标已存在时，先证明这份是我上次留下的。
    if link:
        reason = link_guard(ctx, plan, sub, path)
    elif actual is not None:
        reason = guarded(ctx, plan, sub, path, actual)
    else:
        reason = None
    if reason:
        plan.block(sub, reason)
        return False
    plan.change(sub, "%s → %s" % (summary, path),
                _file_writer(ctx, sub, path, desired, version))
    return True


def link_guard(ctx, plan, cid, path):
    """目标本身是符号链接时的规则：默认不接管。

    顺着链接写，改的是别人那个文件，而备份只存得下「链接指向哪」——
    restore 之后会一脸无辜地报成功，被改写的那份原内容却已经没了。
    --force 时改为替换链接自己（备份 kind=symlink，restore 把链接接回去），
    绝不去动它指向的文件。
    """
    reason = "%s 是符号链接（-> %s），顺着它写会改到链接之外的文件，不接管" % (path, os.readlink(path))
    if ctx.force:
        plan.note(cid, "--force：替换符号链接本身而不是它指向的文件 —— %s（原链接已备份）" % reason)
        return None
    return reason


def plan_skill(comp, ctx, plan):
    cid = comp["id"]
    name = comp["name"]
    body = read_text(os.path.join(REPO_ROOT, comp["body"]))
    lines = [
        "正文真源：%s" % comp["body"],
        "source=%s revision=%s" % (comp.get("source"), comp.get("revision")),
        "depends_on=%s" % (comp.get("depends_on") or []),
    ]
    desired_map = {}   # 本次运行结束后受管副本「应该」长什么样，历史副本判重用它
    missing = [dep for dep in comp.get("depends_on", []) if not ctx.skill_available(dep)]
    if missing:
        lines.append("结论：跳过（依赖缺失）")
        plan.observe(cid, lines)
        plan.note(cid, "跳过安装：依赖 %s 未在本机任何已声明 Skill 目录中发现，不装跑不起来的 Skill" % missing)
        return

    for client in sorted(comp["clients"]):
        spec = comp["clients"][client]
        skill_dir = os.path.join(expand(spec["dir"]), name)
        target = os.path.join(skill_dir, "SKILL.md")
        frontmatter = (read_text(os.path.join(REPO_ROOT, spec["frontmatter"]))
                       if "frontmatter" in spec else None)
        try:
            desired = render_skill(frontmatter, body)
        except ValueError as exc:
            die("%s/%s: %s" % (cid, client, exc))
        client_ok = plan_managed_file(ctx, plan, lines, client, "%s:%s" % (cid, client), target, desired,
                                      comp.get("revision"),
                                      "渲染 %s 的 %s 客户端正文" % (name, client))
        if client_ok:
            desired_map[target] = desired
        # 附带文件：客户端专属的界面 / 策略描述（如 Codex 的 agents/openai.yaml）。
        # 不带上它，收敛到单副本时会把 allow_implicit_invocation:false 这类策略静悄悄丢掉。
        for rel in sorted(spec.get("files", {})):
            fpath = os.path.join(skill_dir, rel)
            want = read_text(os.path.join(REPO_ROOT, spec["files"][rel]))
            file_ok = plan_managed_file(ctx, plan, lines, client, "%s:%s:%s" % (cid, client, rel),
                                        fpath, want, comp.get("revision"),
                                        "写入 %s 的附带文件" % name)
            if file_ok:
                desired_map[fpath] = want
            else:
                client_ok = False
        if spec.get("link_from"):
            link = os.path.join(expand(spec["link_from"]), name)
            bad_parent = symlink_ancestor(link)
            if bad_parent:
                lines.append("%s：符号链接 %s 父目录是符号链接（%s -> %s），拒绝越界"
                             % (client, link, bad_parent, os.readlink(bad_parent)))
                plan.block("%s:%s-link" % (cid, client),
                           "%s 的父目录 %s 是符号链接（-> %s），拒绝穿透外部目录（--force 也不接管）"
                           % (link, bad_parent, os.readlink(bad_parent)))
            elif not client_ok:
                lines.append("%s：跳过符号链接 %s（正文或配套文件未通过规划）" % (client, link))
            else:
                want = os.path.relpath(skill_dir, os.path.dirname(link))
                have = os.readlink(link) if os.path.islink(link) else None
                lines.append("%s：符号链接 %s -> %s" % (client, link, have or "缺失"))
                if have != want:
                    if have is None and os.path.exists(link):
                        plan.block("%s:%s" % (cid, client), "%s 已存在且不是符号链接，不覆盖" % link)
                    else:
                        plan.change("%s:%s-link" % (cid, client),
                                    "建立符号链接 %s -> %s" % (link, want),
                                    _link_writer(ctx, cid, client, link, want))

    # 历史副本：同一个 Skill 在多个客户端目录里各放一份，会被聚合发现成重名。
    # 只清 Profile 显式点名的路径，且只在「里面每个文件都能在受管副本里找到一模一样的对应物」时动手 ——
    # 换句话说：删掉不丢任何内容。有一个文件对不上，就整条交给人。
    managed = [os.path.join(expand(spec["dir"]), name) for spec in comp["clients"].values()]
    for index, raw in enumerate(comp.get("stale_copies", [])):
        stale_dir = expand(raw)
        sub = "%s:stale%d" % (cid, index)
        bad_parent = symlink_ancestor(stale_dir)
        if bad_parent:
            lines.append("历史副本 %s：父目录是符号链接（%s -> %s），拒绝越界"
                         % (stale_dir, bad_parent, os.readlink(bad_parent)))
            plan.block(sub, "%s 的父目录 %s 是符号链接（-> %s），拒绝穿透外部目录（--force 也不接管）"
                       % (stale_dir, bad_parent, os.readlink(bad_parent)))
            continue
        if os.path.islink(stale_dir):
            # 关键：符号链接要按链接删。顺着它 listdir/unlink 会删到受管副本的真身。
            lines.append("历史副本 %s：是符号链接 -> %s，删链接即可" % (stale_dir, os.readlink(stale_dir)))
            plan.change(sub, "删除历史符号链接（不碰它指向的真身）：%s" % stale_dir,
                        _stale_link_remover(ctx, sub, stale_dir))
            continue
        if not os.path.exists(stale_dir):
            lines.append("历史副本 %s：已不存在 ✓" % stale_dir)
            continue
        bad_subdirs = symlink_subdirs(stale_dir)
        if bad_subdirs:
            lines.append("历史副本 %s：内含符号链接子目录 %s，拒绝越界删除" % (stale_dir, bad_subdirs))
            plan.block(sub, "%s 内含符号链接子目录 %s，拒绝清理（--force 也不接管）"
                       % (stale_dir, bad_subdirs))
            continue
        files = sorted(relative_files(stale_dir))
        lines.append("历史副本 %s：仍在（内含 %s）" % (stale_dir, files))
        orphans = [rel for rel in files
                   if not has_identical_copy(stale_dir, rel, managed, desired_map)
                   and not recorded_as_ours(ctx, os.path.join(stale_dir, rel))]
        if orphans:
            reason = ("%s 里的 %s 在受管副本里没有内容相同的对应物，删了会丢东西，交给人处理"
                      % (stale_dir, orphans))
            if not ctx.force:
                plan.block(sub, reason)
                continue
            plan.note(sub, "--force 删除历史副本：%s（每个文件仍逐一备份，restore 撤得回）" % reason)
        plan.change(sub, "删除历史副本（%d 个文件，%s，仍逐一备份）：%s"
                    % (len(files), "--force 指定" if orphans else "内容都在受管副本里", stale_dir),
                    _stale_remover(ctx, sub, stale_dir, files))
    plan.observe(cid, lines)


def relative_files(root):
    for dirpath, _dirnames, filenames in os.walk(root):
        for filename in filenames:
            yield os.path.relpath(os.path.join(dirpath, filename), root)


def has_identical_copy(stale_dir, rel, managed_dirs, desired_map):
    """受管副本里有没有一份逐字节相同的它。

    要看「本次运行写完之后」的形态：附带文件与历史副本清理常常在同一次 apply 里，
    只看磁盘现状会让第一次 apply 永远判 block，第二次才肯删。
    """
    src = os.path.join(stale_dir, rel)
    if os.path.islink(src):
        return False  # 链接的语义不是内容，别自作主张
    digest = sha256_file(src)
    for managed_dir in managed_dirs:
        twin = os.path.join(managed_dir, rel)
        if symlink_ancestor(twin):
            continue
        if twin in desired_map:
            if sha256_text(desired_map[twin]) == digest:
                return True
            continue
        if os.path.isfile(twin) and not os.path.islink(twin) and sha256_file(twin) == digest:
            return True
    return False


def recorded_as_ours(ctx, path):
    """这份历史副本是不是本入口自己写下、之后没人动过的。

    是的话删它不丢任何东西 —— 内容随时能从仓库重新渲染出来，
    不必因为「新版正文多了一行 author」就把清理永久卡在 block。
    """
    if symlink_ancestor(path) or not os.path.isfile(path) or os.path.islink(path):
        return False
    digest = sha256_file(path)
    for entry in ctx.state.get("components", {}).values():
        if entry.get("path") == path and entry.get("sha256_after_apply") == digest:
            return True
    return False


def _stale_link_remover(ctx, sub, link):
    def action():
        abs_link = os.path.abspath(link)
        parent = os.path.dirname(abs_link)
        name = os.path.basename(abs_link)
        ensure_no_symlink_ancestor(abs_link, "删除")
        with open_safe_dir(parent, create=False) as (dir_fd, _):
            entry = ctx.backup_save(link, component=sub, kind="symlink", src_dir_fd=dir_fd)
            safe_unlink_in_dir(dir_fd, name, display_path=link, expect_symlink=True)
            ctx.backup.mark_written(entry, src_dir_fd=dir_fd)
        ctx.state.get("components", {}).pop(sub, None)
    return action


def _stale_remover(ctx, sub, stale_dir, files):
    def action():
        abs_stale = os.path.abspath(stale_dir)
        ensure_no_symlink_ancestor(abs_stale, "删除")
        if os.path.islink(abs_stale):
            raise RuntimeError("%s 在删除前变成了符号链接，拒绝顺着链接删除" % stale_dir)
        with open_safe_dir(abs_stale, create=False):
            bad_subdirs = symlink_subdirs(abs_stale)
            if bad_subdirs:
                raise RuntimeError("%s 内含符号链接子目录 %s，拒绝删除" % (stale_dir, bad_subdirs))
        dirs_to_prune = set([abs_stale])
        for dirpath, dirnames, _filenames in os.walk(abs_stale):
            for dirname in dirnames:
                candidate = os.path.join(dirpath, dirname)
                if not os.path.islink(candidate):
                    dirs_to_prune.add(candidate)
        for rel in files:
            target = os.path.join(abs_stale, rel)
            ensure_no_symlink_ancestor(target, "删除")
            parent = os.path.dirname(target)
            name = os.path.basename(target)
            cur = parent
            while cur and _is_under(cur, abs_stale):
                dirs_to_prune.add(cur)
                if cur == abs_stale:
                    break
                cur = os.path.dirname(cur)
            owners = [k for k, v in ctx.state.get("components", {}).items()
                      if v.get("path") == target]
            with open_safe_dir(parent, create=False) as (dir_fd, _):
                entry = ctx.backup_save(target, component="%s:%s" % (sub, rel), kind="file",
                                        state_keys=owners, src_dir_fd=dir_fd)
                safe_unlink_in_dir(dir_fd, name, display_path=target)
                ctx.backup.mark_written(entry, src_dir_fd=dir_fd)
            # 旧版 Profile 可能把这个副本记成了一个正式组件，一并销号（回滚时按 state_before 复原）
            for cid in owners:
                ctx.state["components"].pop(cid)
        safe_rmdir_empty(sorted(dirs_to_prune, key=len, reverse=True))
        ctx.state.get("components", {}).pop(sub, None)
    return action


def _file_writer(ctx, sub, path, content, version):
    def action():
        abs_path = os.path.abspath(path)
        parent = os.path.dirname(abs_path)
        name = os.path.basename(abs_path)
        ensure_no_symlink_ancestor(abs_path, "写入")
        created_dirs = []
        wrote = False
        try:
            with open_safe_dir(parent, create=True) as (dir_fd, created_dirs):
                try:
                    st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
                    if stat.S_ISLNK(st.st_mode) and not ctx.force:
                        raise RuntimeError("%s 是符号链接（-> %s），拒绝写入"
                                           % (path, os.readlink(name, dir_fd=dir_fd)))
                except FileNotFoundError:
                    pass
                entry = ctx.backup_save(
                    path, component=sub, kind="file",
                    created_dir=(created_dirs[-1] if created_dirs else None),
                    created_dirs=created_dirs,
                    src_dir_fd=dir_fd,
                )
                atomic_write_in_dir(
                    dir_fd, name, content.encode("utf-8"),
                    allow_replace_symlink=ctx.force, prefix=".aiwb-file-",
                )
                wrote = True
                ctx.backup.mark_written(entry, src_dir_fd=dir_fd)
        finally:
            if not wrote and created_dirs:
                safe_rmdir_empty(reversed(created_dirs))
        ctx.record(sub, {"path": path, "sha256_after_apply": sha256_text(content),
                         "version": version, "owner": "ai-workbench-repo"})
    return action


def _link_writer(ctx, cid, client, link, want):
    def action():
        abs_link = os.path.abspath(link)
        parent = os.path.dirname(abs_link)
        name = os.path.basename(abs_link)
        ensure_no_symlink_ancestor(abs_link, "写入")
        created_dirs = []
        wrote = False
        try:
            with open_safe_dir(parent, create=True) as (dir_fd, created_dirs):
                entry = ctx.backup_save(
                    link, component="%s:%s-link" % (cid, client),
                    kind="symlink",
                    created_dir=(created_dirs[-1] if created_dirs else None),
                    created_dirs=created_dirs,
                    src_dir_fd=dir_fd,
                )
                safe_symlink_in_dir(dir_fd, name, want, display_path=link)
                wrote = True
                ctx.backup.mark_written(entry, src_dir_fd=dir_fd)
        finally:
            if not wrote and created_dirs:
                safe_rmdir_empty(reversed(created_dirs))
        ctx.record("%s:%s-link" % (cid, client),
                   {"path": link, "sha256_after_apply": None, "version": None,
                    "owner": "ai-workbench-repo"})
    return action


# --------------------------------------------------------------------------
# 组件类型 4：installer（包住已存在的安装器）
# --------------------------------------------------------------------------

def plan_installer(comp, ctx, plan):
    cid = comp["id"]
    # installer 的命令里可能带仓库内相对路径（如 --file=packages/macos.Brewfile），
    # 固定在本目录执行，使其与调用方的 CWD 无关。
    code, out = ctx.login(comp["check_cmd"], cwd=HERE)
    plan.observe(cid, [
        "owner：%s" % comp["owner"],
        "check_cmd：%s → rc=%d" % (comp["check_cmd"], code),
        "输出：%s" % first_line(out),
        "note：%s" % comp.get("note", ""),
    ])
    if code == 0:
        plan.note(cid, "安装器报告无缺项")
        return

    def action():
        rc, text = ctx.login(comp["apply_cmd"], cwd=HERE)
        sys.stdout.write(text)
        if rc != 0:
            raise RuntimeError("apply_cmd 失败（rc=%d）：%s" % (rc, comp["apply_cmd"]))
        ctx.record(cid, {"path": comp["check_cmd"], "sha256_after_apply": None,
                         "version": None, "owner": comp["owner"]})

    plan.change(cid, "运行安装器：%s" % comp["apply_cmd"], action)


def _unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate JSON key: %s' % key)
        result[key] = value
    return result


def _reject_json_constant(value):
    raise ValueError('invalid JSON constant: %s' % value)


def read_claude_settings(path):
    abs_path = os.path.abspath(path)
    bad = symlink_ancestor(abs_path)
    if bad:
        raise ValueError('settings parent is a symlink: %s' % bad)
    if os.path.islink(abs_path):
        raise ValueError('settings path is a symlink')
    parent = os.path.dirname(abs_path)
    name = os.path.basename(abs_path)
    try:
        with open_safe_dir(parent, create=False) as (dir_fd, _):
            st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
            if stat.S_ISLNK(st.st_mode):
                raise ValueError('settings path is a symlink')
            if not stat.S_ISREG(st.st_mode):
                raise ValueError('settings path is not a file')
            raw_bytes, _ = read_file_in_dir(dir_fd, name)
            text = raw_bytes.decode('utf-8')
    except FileNotFoundError:
        return {}, None
    except RuntimeError as exc:
        raise ValueError(str(exc))
    data = json.loads(text, object_pairs_hook=_unique_json_object, parse_constant=_reject_json_constant)
    if not isinstance(data, dict) or not isinstance(data.get('hooks', {}), dict):
        raise ValueError('settings and hooks must be JSON objects')
    groups = data.get('hooks', {}).get('PreToolUse', [])
    if not isinstance(groups, list) or any(not isinstance(g, dict) or
            not isinstance(g.get('hooks', []), list) or
            any(not isinstance(h, dict) for h in g.get('hooks', [])) for g in groups):
        raise ValueError('PreToolUse must be an array of hook groups')
    return data, text


def _write_claude_settings_in_dir(dir_fd, name, data, expected_raw):
    _validate_entry_name(name)
    written_raw = json.dumps(data, ensure_ascii=False, indent=2) + '\n'
    mode = 0o600
    try:
        st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        if stat.S_ISLNK(st.st_mode):
            raise RuntimeError('settings path is a symlink')
        if not stat.S_ISREG(st.st_mode):
            raise RuntimeError('settings path is not a file')
        mode = stat.S_IMODE(st.st_mode)
    except FileNotFoundError:
        pass
    tmp_name = None
    tmp_fd = None
    for _ in range(32):
        candidate = '.aiwb-settings-%s.tmp' % os.urandom(6).hex()
        try:
            tmp_fd = os.open(
                candidate,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0),
                0o600,
                dir_fd=dir_fd,
            )
            tmp_name = candidate
            break
        except FileExistsError:
            continue
    if tmp_fd is None:
        raise RuntimeError('cannot create temporary settings file')
    replaced = False
    try:
        os.fchmod(tmp_fd, mode)
        with os.fdopen(tmp_fd, 'w', encoding='utf-8') as handle:
            tmp_fd = None
            handle.write(written_raw)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            st_now = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
            if stat.S_ISLNK(st_now.st_mode):
                raise ValueError('settings path is a symlink')
            if not stat.S_ISREG(st_now.st_mode):
                raise ValueError('settings path is not a file')
            now_bytes, _ = read_file_in_dir(dir_fd, name)
            current_raw = now_bytes.decode('utf-8')
        except FileNotFoundError:
            current_raw = None
        except (OSError, ValueError, RuntimeError) as exc:
            raise RuntimeError('cannot recheck settings: %s' % exc)
        if current_raw != expected_raw:
            raise RuntimeError('settings changed during write; rerun plan')
        os.replace(tmp_name, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        replaced = True
        return written_raw
    finally:
        if tmp_fd is not None:
            try:
                os.close(tmp_fd)
            except OSError:
                pass
        if tmp_name is not None and not replaced:
            try:
                os.unlink(tmp_name, dir_fd=dir_fd)
            except OSError:
                pass


def write_claude_settings(path, data, expected_raw, dir_fd=None):
    abs_path = os.path.abspath(path)
    parent = os.path.dirname(abs_path)
    name = os.path.basename(abs_path)
    if dir_fd is not None:
        return _write_claude_settings_in_dir(dir_fd, name, data, expected_raw)
    bad = symlink_ancestor(abs_path)
    if bad:
        raise RuntimeError('settings parent is a symlink: %s' % bad)
    created_dirs = []
    wrote = False
    try:
        with open_safe_dir(parent, create=True, mode=0o700) as (fd, created_dirs):
            written_raw = _write_claude_settings_in_dir(fd, name, data, expected_raw)
            wrote = True
            return written_raw
    finally:
        if not wrote and created_dirs:
            safe_rmdir_empty(reversed(created_dirs))


def plan_claude_confirm_absent(comp, ctx, plan):
    cid = comp['id']
    script = expand(comp['path'])
    settings = expand(comp['settings'])
    group = {'matcher': comp.get('matcher', 'Bash|PowerShell'), 'hooks': [{'type': 'command',
             'command': 'python3 ' + shlex.quote(script), 'timeout': 5}]}
    command = group['hooks'][0]['command']
    registration = cid + ':registration'
    script_id = cid + ':script'
    lines = ['script: %s' % script, 'settings: %s' % settings, 'state: absent']
    bad_script_parent = symlink_ancestor(script)
    if bad_script_parent:
        plan.observe(cid, lines)
        plan.block(cid, '%s 的父目录 %s 是符号链接（-> %s），拒绝穿透外部目录（--force 也不接管）'
                   % (script, bad_script_parent, os.readlink(bad_script_parent)))
        return
    if os.path.lexists(script) and not (os.path.isfile(script) or os.path.islink(script)):
        plan.observe(cid, lines)
        plan.block(cid, 'hook script target is not a file')
        return
    try:
        data, raw = read_claude_settings(settings)
    except (OSError, ValueError) as exc:
        plan.observe(cid, lines)
        plan.block(cid, 'cannot inspect settings: %s' % exc)
        return
    groups = data.get('hooks', {}).get('PreToolUse', [])
    matches = [g for g in groups if any(h.get('command') == command for h in g.get('hooks', []))]
    recorded_reg = ctx.state.get('components', {}).get(registration)
    script_is_link = os.path.islink(script)
    script_exists = os.path.lexists(script)
    recorded_script = ctx.state.get('components', {}).get(script_id)
    lines.append('registration: %s' % ('present' if matches else 'absent'))
    lines.append('hook script: %s' % (
        ('symlink -> %s' % os.readlink(script)) if script_is_link else
        ('present' if script_exists else 'absent')))

    reg_block = None
    if len(matches) > 1:
        reg_block = 'ambiguous or duplicate hook registration; inspect manually'
    elif len(matches) == 1:
        matched = matches[0]
        if len(matched.get('hooks', [])) != 1:
            reg_block = 'ambiguous or modified hook registration sharing group with other hooks; inspect manually'
        else:
            if matched != group:
                reg_reason = 'ambiguous or modified hook registration; inspect manually'
            elif not recorded_reg:
                reg_reason = 'matching hook registration is not owned by AIWB'
            elif recorded_reg.get('path') != settings or recorded_reg.get('group') != group:
                reg_reason = 'hook registration ownership record does not match'
            else:
                reg_reason = None
            if reg_reason:
                if ctx.force:
                    plan.note(registration, '--force 接管：%s（移除前仍会备份）' % reg_reason)
                else:
                    reg_block = reg_reason

    script_block = None
    if script_is_link:
        script_block = link_guard(ctx, plan, script_id, script)
    elif script_exists:
        actual_sha = sha256_file(script)
        if not recorded_script or recorded_script.get('sha256_after_apply') is None:
            raw_reason = '%s 已存在，但安装记录里没有它（不是本入口装的），不删除' % script
        elif recorded_script.get('path') != script or recorded_script.get('sha256_after_apply') != actual_sha:
            raw_reason = '%s 与安装记录不一致（安装后被改过），不删除' % script
        else:
            raw_reason = None
        if raw_reason:
            if ctx.force:
                plan.note(script_id, '--force 接管：%s（删除前仍会备份）' % raw_reason)
            else:
                script_block = raw_reason

    plan.observe(cid, lines)
    if reg_block or script_block:
        if reg_block:
            plan.block(registration, reg_block)
        if script_block:
            plan.block(script_id, script_block)
        return

    if not matches and not script_exists:
        if recorded_reg is not None or recorded_script is not None:
            def clear_stale_state():
                ctx.state.get('components', {}).pop(registration, None)
                ctx.state.get('components', {}).pop(script_id, None)
            plan.change(cid, 'clear stale ownership record for retired hook', clear_stale_state)
        else:
            plan.note(cid, 'retired hook is already absent')
        return

    # Components targeting the same settings file share only writes made by this apply.
    ctx.claude_settings_expected.setdefault(settings, raw)
    script_shape = current_shape(script)
    if matches and script_exists:
        reg_state_keys = [registration]
        script_state_keys = [script_id]
    elif matches:
        reg_state_keys = [registration, script_id]
        script_state_keys = []
    else:
        reg_state_keys = []
        script_state_keys = [script_id, registration]

    if matches:
        matched_group = matches[0]

        def unregister():
            try:
                current, current_raw = read_claude_settings(settings)
            except (OSError, ValueError) as exc:
                raise RuntimeError('cannot inspect settings: %s' % exc)
            if current_raw != ctx.claude_settings_expected[settings]:
                raise RuntimeError('settings changed after planning; rerun plan')
            if current_shape(script) != script_shape:
                raise RuntimeError('hook target changed after planning; rerun plan')
            cur_groups = current.get('hooks', {}).get('PreToolUse', [])
            cur_matches = [(idx, g) for idx, g in enumerate(cur_groups)
                           if any(h.get('command') == command for h in g.get('hooks', []))]
            if len(cur_matches) != 1 or cur_matches[0][1] != matched_group:
                raise RuntimeError('hook registration changed after planning; rerun plan')
            group_index = cur_matches[0][0]
            parent = os.path.dirname(os.path.abspath(settings))
            with open_safe_dir(parent, create=False) as (dir_fd, _):
                entry = ctx.backup_save(
                    settings, component=registration, kind='json_hook',
                    state_keys=reg_state_keys, backup_mode=0o600,
                    src_dir_fd=dir_fd,
                )
                del cur_groups[group_index]
                removed_event = False
                removed_hooks = False
                if not cur_groups:
                    del current['hooks']['PreToolUse']
                    removed_event = True
                if not current.get('hooks'):
                    current.pop('hooks', None)
                    removed_hooks = True
                entry['json_hook'] = {
                    'action': 'remove',
                    'group': matched_group,
                    'index': group_index,
                    'removed_event': removed_event,
                    'removed_hooks': removed_hooks,
                    'applied': False,
                }
                ctx.backup._flush()
                ctx.claude_settings_expected[settings] = write_claude_settings(
                    settings, current, current_raw, dir_fd=dir_fd)
                entry['json_hook']['applied'] = True
                ctx.backup.mark_written(entry, src_dir_fd=dir_fd)
            for key in reg_state_keys:
                ctx.state.get('components', {}).pop(key, None)

        plan.change(registration, 'remove retired Claude PreToolUse hook', unregister)

    if script_exists:
        def remove_script():
            try:
                _data, now = read_claude_settings(settings)
            except (OSError, ValueError) as exc:
                raise RuntimeError('cannot inspect settings: %s' % exc)
            if now != ctx.claude_settings_expected[settings] or current_shape(script) != script_shape:
                raise RuntimeError('hook target changed after planning; rerun plan')
            abs_script = os.path.abspath(script)
            parent = os.path.dirname(abs_script)
            name = os.path.basename(abs_script)
            ensure_no_symlink_ancestor(abs_script, '删除')
            with open_safe_dir(parent, create=False) as (dir_fd, _):
                entry = ctx.backup_save(
                    script, component=script_id,
                    kind=('symlink' if script_is_link else 'file'),
                    state_keys=script_state_keys,
                    src_dir_fd=dir_fd,
                )
                safe_unlink_in_dir(
                    dir_fd, name, display_path=script,
                    expect_symlink=script_is_link,
                )
                ctx.backup.mark_written(entry, src_dir_fd=dir_fd)
            for key in script_state_keys:
                ctx.state.get('components', {}).pop(key, None)

        plan.change(script_id, 'remove retired hook script → %s' % script, remove_script)


def plan_claude_confirm(comp, ctx, plan):
    cid = comp['id']
    state = comp.get('state', 'present')
    if state == 'absent':
        plan_claude_confirm_absent(comp, ctx, plan)
        return
    if state != 'present':
        plan.observe(cid, ['state: %r' % (state,)])
        plan.block(cid, 'unsupported claude_confirm state: %r' % (state,))
        return
    script = expand(comp['path'])
    settings = expand(comp['settings'])
    source = os.path.join(REPO_ROOT, comp['source'])
    group = {'matcher': comp.get('matcher', 'Bash|PowerShell'), 'hooks': [{'type': 'command',
             'command': 'python3 ' + shlex.quote(script), 'timeout': 5}]}
    command = group['hooks'][0]['command']
    registration = cid + ':registration'
    script_id = cid + ':script'
    lines = ['script: %s' % script, 'settings: %s' % settings]
    bad_script_parent = symlink_ancestor(script)
    if bad_script_parent:
        plan.observe(cid, lines)
        plan.block(cid, '%s 的父目录 %s 是符号链接（-> %s），拒绝穿透外部目录（--force 也不接管）'
                   % (script, bad_script_parent, os.readlink(bad_script_parent)))
        return
    if os.path.lexists(script) and not (os.path.isfile(script) or os.path.islink(script)):
        plan.observe(cid, lines)
        plan.block(cid, 'hook script target is not a file')
        return
    try:
        desired = read_text(source)
        data, raw = read_claude_settings(settings)
    except (OSError, ValueError) as exc:
        plan.observe(cid, lines)
        plan.block(cid, 'cannot inspect source or settings: %s' % exc)
        return
    groups = data.get('hooks', {}).get('PreToolUse', [])
    if groups:
        plan.note(cid, 'existing PreToolUse hooks are preserved and may also request confirmation')
    matches = [g for g in groups if any(h.get('command') == command for h in g.get('hooks', []))]
    lines.append('registration: %s' % ('present' if matches else 'absent'))
    recorded = ctx.state.get('components', {}).get(registration)
    if len(matches) > 1 or (matches and matches[0] != group):
        plan.observe(cid, lines)
        plan.block(cid, 'ambiguous or modified hook registration; inspect manually')
        return
    if matches and not recorded:
        plan.observe(cid, lines)
        plan.block(cid, 'matching hook registration is not owned by AIWB')
        return
    if matches and (recorded.get('path') != settings or recorded.get('group') != group):
        plan.observe(cid, lines)
        plan.block(cid, 'hook registration ownership record does not match')
        return
    if not matches and recorded and not ctx.force:
        plan.observe(cid, lines)
        plan.block(cid, 'previously managed hook registration was removed; inspect or use --force')
        return
    subplan = Plan()
    plan_managed_file(ctx, subplan, lines, 'hook script', script_id, script,
                      desired, 'in-repo', 'install hook script')
    plan.observe(cid, lines)
    plan.notes.extend(subplan.notes)
    if subplan.blocked:
        plan.blocked.extend(subplan.blocked)
        return
    # Components targeting the same settings file share only writes made by this apply.
    ctx.claude_settings_expected.setdefault(settings, raw)
    script_shape = current_shape(script)
    for sub, summary, action in subplan.changes:
        def guarded_script_write(action=action):
            try:
                _data, now = read_claude_settings(settings)
            except (OSError, ValueError) as exc:
                raise RuntimeError('cannot inspect settings: %s' % exc)
            if now != ctx.claude_settings_expected[settings] or current_shape(script) != script_shape:
                raise RuntimeError('hook target changed after planning; rerun plan')
            action()
        plan.change(sub, summary, guarded_script_write)
    if not matches:
        def register():
            try:
                current, current_raw = read_claude_settings(settings)
            except (OSError, ValueError) as exc:
                raise RuntimeError('cannot inspect settings: %s' % exc)
            if current_raw != ctx.claude_settings_expected[settings]:
                raise RuntimeError('settings changed after planning; rerun plan')
            parent = os.path.dirname(os.path.abspath(settings))
            created_dirs = []
            wrote = False
            try:
                with open_safe_dir(parent, create=True, mode=0o700) as (dir_fd, created_dirs):
                    entry = ctx.backup_save(
                        settings, component=registration, kind='json_hook',
                        created_dir=(created_dirs[-1] if created_dirs else None),
                        created_dirs=created_dirs, backup_mode=0o600,
                        src_dir_fd=dir_fd,
                    )
                    entry['json_hook'] = {'group': group, 'created_hooks': 'hooks' not in current,
                                          'created_event': 'PreToolUse' not in current.get('hooks', {}),
                                          'applied': False}
                    ctx.backup._flush()
                    current.setdefault('hooks', {}).setdefault('PreToolUse', []).append(group)
                    ctx.claude_settings_expected[settings] = write_claude_settings(
                        settings, current, current_raw, dir_fd=dir_fd)
                    wrote = True
                    entry['json_hook']['applied'] = True
                    ctx.backup.mark_written(entry, src_dir_fd=dir_fd)
            finally:
                if not wrote and created_dirs:
                    safe_rmdir_empty(reversed(created_dirs))
            ctx.record(registration, {'path': settings, 'owner': 'ai-workbench-repo',
                                      'group': group})
        plan.change(registration, 'register one Claude PreToolUse hook', register)


PLANNERS = {
    "claude_confirm": plan_claude_confirm,
    "config_block": plan_config_block,
    "tool": plan_tool,
    "skill": plan_skill,
    "installer": plan_installer,
}


def selected_components(profile, only):
    by_id = {c["id"]: c for c in profile["components"]}
    if only:
        unknown = sorted(set(only) - set(by_id))
        if unknown:
            die("--only 里有未知 id：%s" % ", ".join(unknown))
    selected = set()

    def include(cid, path):
        if cid not in by_id:
            die("install_with 引用未知组件：%s" % cid)
        if cid in path:
            die("install_with 循环：%s" % " -> ".join(path + [cid]))
        if cid in selected:
            return
        for companion in by_id[cid].get("install_with", []):
            include(companion, path + [cid])
        selected.add(cid)

    for cid in sorted(only or {key for key, value in by_id.items() if not value.get('opt_in')}):
        include(cid, [])
    return [c for c in profile["components"] if c["id"] in selected]


def build_plan(ctx, only, *, planners=None):
    components = selected_components(ctx.profile, only)
    if planners is None:
        planners = PLANNERS
        probe_tools(ctx, [c for c in components if c["type"] == "tool"])
    ctx.planned_ids = set(c["id"] for c in components)
    plan = Plan()
    for comp in components:
        planner = planners.get(comp["type"])
        if planner is None:
            die("未知组件类型 %r（id=%s）" % (comp["type"], comp["id"]))
        planner(comp, ctx, plan)
    return plan


# --------------------------------------------------------------------------
# 内建只读检查 1：hook 重复
# --------------------------------------------------------------------------

def normalize_command(text):
    """比较前剔除明确的机器路径元数据，避免把正常差异误报成漂移。"""
    text = text.strip().strip("'\"")
    text = text.replace(os.path.expanduser("~"), "~")
    # lazy: 只归一化已实测存在的 hash 段形态（~/.trae/l1/<hash>/），够用；出现新形态再加。
    text = re.sub(r"/[0-9a-f]{8,}/", "/<hash>/", text)
    return re.sub(r"\s+", " ", text)


def read_hooks(path):
    """返回 [(event, matcher, 原始 command)]。"""
    hooks = []
    if not os.path.isfile(path):
        return hooks
    if path.endswith(".json"):
        try:
            data = json.loads(read_text(path))
        except ValueError as exc:
            return [("(解析失败)", str(exc), path)]
        for event, groups in sorted((data.get("hooks") or {}).items()):
            for group in groups or []:
                matcher = group.get("matcher", "(无 matcher)")
                for entry in group.get("hooks") or []:
                    hooks.append((event, matcher, entry.get("command", "")))
        return hooks
    # lazy: TOML 用行扫描而不是完整解析器 —— Python 3.9 没有 tomllib，这个检查只读只报告。
    event = None
    matcher = "(无 matcher)"
    in_hooks_table = False
    for line in read_text(path).splitlines():
        head = re.match(r"^\[\[hooks\.([A-Za-z]+)(\.hooks)?\]\]", line.strip())
        if head:
            if head.group(2):
                in_hooks_table = True
            else:
                event = head.group(1)
                matcher = "(无 matcher)"
                in_hooks_table = False
            continue
        if line.strip().startswith("[") and not head:
            # 进入别的 table，hook 上下文结束
            event = None
            in_hooks_table = False
        matched = re.match(r"^\s*matcher\s*=\s*(.+)$", line)
        if matched and event and not in_hooks_table:
            matcher = matched.group(1).strip()
        command = re.match(r"^\s*command\s*=\s*(.+)$", line)
        if command and event and in_hooks_table:
            hooks.append((event, matcher, command.group(1).strip()))
    return hooks


def check_hooks(ctx, report):
    report.section("HOOK 重复检查（只读，不改写第三方安装器正文）")
    duplicates = 0
    for client, spec in sorted(ctx.profile.get("clients", {}).items()):
        for raw in spec.get("hook_files", []):
            path = expand(raw)
            hooks = read_hooks(path)
            if not os.path.isfile(path):
                report.line("  %s %s：文件不存在" % (client, raw))
                continue
            seen = {}
            for event, matcher, command in hooks:
                key = (event, normalize_command(command))
                seen.setdefault(key, []).append(matcher)
            report.line("  %s %s：%d 条 hook / %d 个 (event, 归一化 command) 组合"
                        % (client, raw, len(hooks), len(seen)))
            for (event, command), matchers in sorted(seen.items()):
                if len(matchers) > 1:
                    duplicates += 1
                    report.line("    重复 ✗ %s ×%d matcher=%s command=%s"
                                % (event, len(matchers), matchers, command))
    for note in ctx.profile.get("hook_notes", []):
        report.line("  规则来源说明：%s" % note)
    report.line("  重复项合计：%d" % duplicates)
    return duplicates


# --------------------------------------------------------------------------
# 内建只读检查 2：Skill 发现
# --------------------------------------------------------------------------

def parse_frontmatter(path):
    return parse_frontmatter_text(read_text(path))


def parse_frontmatter_text(text):
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, "缺少 frontmatter 起始 ---"
    data = {}
    for line in lines[1:]:
        if line.strip() == "---":
            return data, None
        if ":" in line:
            key, value = line.split(":", 1)
            data[key.strip()] = value.strip()
    return None, "frontmatter 未闭合"


def check_skills(ctx, report):
    report.section("SKILL 发现检查（安装目录数 ≠ 客户端可发现数 ≠ 本轮实际调用）")
    errors = check_skill_dir_hygiene(ctx, report)
    errors += check_skill_duplicates(ctx, report)
    for note in ctx.profile.get("skill_notes", []):
        report.line("  判断：%s" % note)
    report.line("  本轮实际调用：未观测 —— env.py 不驱动客户端会话，调用量需在客户端里看")
    report.line("  Skill 发现错误合计：%d" % errors)
    return errors


def check_skill_dir_hygiene(ctx, report):
    """目录级卫生：断链、缺 SKILL.md、frontmatter 解析、目录名与 name 是否一致。"""
    errors = 0
    for client, path in ctx.declared_skill_dirs():
        if not os.path.isdir(path):
            report.line("  %s %s：目录不存在" % (client, path))
            continue
        entries = sorted(e for e in os.listdir(path) if not e.startswith("."))
        healthy = []
        for name in entries:
            full = os.path.join(path, name)
            if os.path.islink(full) and not os.path.exists(full):
                errors += 1
                report.line("    断链 ✗ %s -> %s" % (full, os.readlink(full)))
                continue
            skill_md = os.path.join(full, "SKILL.md")
            if not os.path.isfile(skill_md):
                report.line("    非 Skill 目录（无 SKILL.md，不计入可发现）：%s" % name)
                continue
            data, err = parse_frontmatter(skill_md)
            if err:
                errors += 1
                report.line("    解析错误 ✗ %s：%s" % (name, err))
                continue
            if data.get("name") and data["name"] != name:
                errors += 1
                report.line("    name 不一致 ✗ 目录=%s frontmatter=%s" % (name, data["name"]))
                continue
            healthy.append(name)
        report.line("  %s %s：安装目录 %d 项 / 结构完好 %d 项" % (client, path, len(entries), len(healthy)))
    return errors


def discover_client_skills(ctx, client, spec):
    """返回 (来源说明, {name: [路径...]}, 失败原因)。

    重名只能在「客户端自己看到的全集」里判断：Codex 与 Trae 都会把 ~/.agents/skills
    和自己的目录合到一起（2026-09-07 三台机器用 app-server skills/list 实测），
    所以按单个目录各扫各的必然漏报。优先问客户端，问不到才退回聚合目录扫描。
    """
    cmd = spec.get("discovery_cmd")
    if cmd:
        code, out = ctx.login(cmd, cwd=HERE)
        if code != 0:
            return None, None, "原生发现失败（rc=%d）：%s" % (code, first_line(out))
        found = {}
        for line in out.splitlines():
            if "\t" not in line:
                continue
            name, path = line.split("\t", 1)
            found.setdefault(name.strip(), []).append(path.strip())
        return "客户端原生发现（%s）" % cmd, found, None
    dirs = spec.get("discovery_dirs")
    if not dirs:
        return None, None, None  # 这个条目只是个共享目录，没有独立客户端
    found = {}
    for raw in dirs:
        root = expand(raw)
        if not os.path.isdir(root):
            continue
        for name in sorted(os.listdir(root)):
            skill_md = os.path.join(root, name, "SKILL.md")
            if os.path.isfile(skill_md):
                found.setdefault(name, []).append(skill_md)
    return "聚合目录扫描（%s）" % ", ".join(dirs), found, None


def check_skill_duplicates(ctx, report):
    errors = 0
    for client, spec in sorted(ctx.profile.get("clients", {}).items()):
        source, found, failure = discover_client_skills(ctx, client, spec)
        if failure:
            errors += 1
            report.line("  %s：无法确认可发现集合 ✗ %s" % (client, failure))
            continue
        if found is None:
            continue
        if spec.get("require_profile_skills"):
            expected = {c["name"] for c in ctx.profile["components"]
                        if c["type"] == "skill" and c["id"] in ctx.planned_ids}
            missing = sorted(expected - set(found))
            if missing:
                errors += 1
                report.line("  %s：缺少 Profile Skill ✗ %s" % (client, ", ".join(missing)))
        if spec.get("discovery_format") == "commands":
            report.line("  %s：原生命令发现 %d 项（ACP 不提供源文件路径，不能证明文件归属或实际执行）"
                        % (client, len(found)))
            if "README" in found:
                report.line("    额外原生命令 skill:README：保留上游索引，不计入第一方 Skill 验收，不修改文件")
            # Names are the only native identity; do not fabricate source paths.
            for name, commands in sorted(found.items()):
                if len(commands) != 1:
                    errors += 1
                    report.line("    重复命令 ✗ %s" % name)
            continue
        dups = 0
        for name in sorted(found):
            paths = found[name]
            realpaths = sorted(set(os.path.realpath(p) for p in paths))
            if len(realpaths) > 1:
                dups += 1
                errors += 1
                report.line("    重名 ✗ %s 同时被发现于：%s" % (name, realpaths))
            elif len(paths) > 1:
                report.line("    同一目标的别名（不算重复，只提示）：%s -> %s" % (name, realpaths[0]))
        report.line("  %s：可发现 %d 项 / 重名 %d 项 —— %s" % (client, len(found), dups, source))
    return errors


# --------------------------------------------------------------------------
# 内建只读检查 3：用户自定义 PATH 行（只报告）
# lazy: 用 Profile 声明的 grep 报告代替静态说明文字 —— 静态文字是断言，不是观测；无需跟进。
# --------------------------------------------------------------------------

def check_path_lines(ctx, report):
    reports = ctx.profile.get("path_line_reports", [])
    if not reports:
        return
    report.section("用户自定义 PATH 行（只报告，不改写）")
    for item in reports:
        path = expand(item["file"])
        if not os.path.isfile(path):
            report.line("  %s：不存在" % path)
            continue
        hits = [(no, line.strip()) for no, line in enumerate(read_text(path).splitlines(), 1)
                if re.search(item["pattern"], line) and "PATH" in line
                and not line.strip().startswith("#")]
        report.line("  %s：命中 /%s/ 的 PATH 行 %d 条 —— %s"
                    % (path, item["pattern"], len(hits), item.get("why", "")))
        for no, line in hits:
            report.line("    第 %d 行：%s" % (no, line))


# --------------------------------------------------------------------------
# 输出
# --------------------------------------------------------------------------

class Report(object):
    def __init__(self):
        self.lines = []

    def section(self, title):
        self.lines.append("")
        self.lines.append("== %s" % title)

    def line(self, text):
        self.lines.append(text)

    def flush(self):
        sys.stdout.write("\n".join(self.lines) + "\n")
        self.lines = []


def print_plan(ctx, plan, verb, report):
    report.line("AI Workbench 环境入口 · %s · profile=%s · host=%s · shell=%s"
                % (verb, ctx.name, socket.gethostname().split(".")[0], ctx.shell))
    report.section("观测（plan / apply / check 共用同一次）")
    for cid, lines in plan.obs:
        report.line("  [%s]" % cid)
        for line in lines:
            report.line("    %s" % line)
    report.section("待改动 %d 项" % len(plan.changes))
    for cid, summary, _action in plan.changes:
        report.line("  ~ %s：%s" % (cid, summary))
    if not plan.changes:
        report.line("  （无）")
    report.section("需要人处理 %d 项" % len(plan.blocked))
    for cid, summary in plan.blocked:
        report.line("  ! %s：%s" % (cid, summary))
    if not plan.blocked:
        report.line("  （无）")
    report.section("只报告 %d 项" % len(plan.notes))
    for cid, text in plan.notes:
        report.line("  - %s：%s" % (cid, text))
    if not plan.notes:
        report.line("  （无）")


# --------------------------------------------------------------------------
# 子命令
# --------------------------------------------------------------------------

def pick_profile(name):
    if name:
        return name
    system = platform.system()
    host = socket.gethostname().split(".")[0]
    compatible = []
    for entry in sorted(os.listdir(PROFILE_DIR)):
        if not entry.endswith(".json"):
            continue
        profile = json.loads(read_text(os.path.join(PROFILE_DIR, entry)))
        if profile.get("os") != system:
            continue
        compatible.append(entry[:-len(".json")])
        for _alias, spec in (profile.get("hosts") or {}).items():
            if spec.get("match_hostname") == host:
                return entry[:-len(".json")]
    if system == "Darwin" and len(compatible) == 1:
        return compatible[0]
    die("判不出 profile：system=%s hostname=%s，请显式 --profile" % (system, host))


def load_profile(name):
    path = os.path.join(PROFILE_DIR, name + ".json")
    if not os.path.isfile(path):
        die("没有这个 profile：%s" % path)
    return json.loads(read_text(path))


def cmd_run(args, verb):
    name = pick_profile(args.profile)
    ctx = Context(load_profile(name), name)
    ctx.force = bool(getattr(args, "force", False))
    plan = build_plan(ctx, set(args.only or []))
    report = Report()
    print_plan(ctx, plan, verb, report)

    exit_code = 0
    if verb == "apply":
        report.section("apply 执行")
        if plan.blocked:
            # 需要人处理的项本身不产生写入（每个 planner 都是 block 后即 return），
            # 所以照常执行可执行的改动，只用非 0 退出码把 blocked 项报出来。
            # 反过来（有 blocked 就一个字都不写）会让 dev-a 这类机器死锁：
            # 修 PATH 的受管块永远因为它自己造成的「工具不可见」而写不进去。
            report.line("  注意：有 %d 项需要人处理（上面的 ! 项）；它们不产生写入，"
                        "本次仍执行可执行的改动，最后以 rc=1 收尾" % len(plan.blocked))
            exit_code = 1
        if not plan.changes:
            report.line("  无变更（幂等）")
        else:
            try:
                ensure_state_boundary(require_backup=True)
            except RuntimeError as exc:
                report.line("  ✗ 状态或备份目录边界检查失败，未执行任何写入：%s" % exc)
                report.flush()
                return 1
        for cid, summary, action in plan.changes:
            report.line("  → %s：%s" % (cid, summary))
            report.flush()
            try:
                action()
            except (RuntimeError, OSError) as exc:
                sys.stdout.write("  ✗ %s 中止：%s\n" % (cid, exc))
                try:
                    save_state(ctx.state)  # 保留已成功项的记录
                except (RuntimeError, OSError) as state_exc:
                    sys.stdout.write("  ✗ 安装记录保存失败：%s\n" % state_exc)
                if ctx.backup.dir:
                    sys.stdout.write("  可用于检查和回滚的备份：%s\n" % ctx.backup.dir)
                return 1
        if plan.changes:
            save_state(ctx.state)
            report.line("  备份目录：%s" % (ctx.backup.dir or "（本次未改动需备份的文件）"))
            report.line("  安装记录：%s" % STATE_PATH)
    elif verb == "check":
        duplicates = check_hooks(ctx, report)
        errors = check_skills(ctx, report)
        check_path_lines(ctx, report)
        report.section("check 断言")
        report.line("  待改动=%d 需人处理=%d hook 重复=%d Skill 发现错误=%d"
                    % (len(plan.changes), len(plan.blocked), duplicates, errors))
        report.line("  说明：配置回滚由 restore 保证；外部软件的降级能力取决于其安装器，本入口不承诺降级")
        if plan.changes or plan.blocked or duplicates or errors:
            report.line("  结论：有漂移 ✗")
            exit_code = 1
        else:
            report.line("  结论：与 Profile 一致 ✓")
    report.flush()
    return exit_code


def current_shape(path):
    """当前这个路径长什么样，用与 manifest 同一套词汇描述。"""
    if os.path.islink(path):
        return ("symlink", os.readlink(path))
    if os.path.isfile(path):
        return ("file", sha256_file(path))
    if os.path.isdir(path):
        return ("dir", None)
    return ("absent", None)


def restore_guard(entry):
    """还原前先证明「现在这份还是 apply 刚写完的那份」，否则不动它。

    这是 restore 不吃掉安装后新增内容的唯一保证：形态对不上就跳过，
    人看过之后再用 --force。config_block 另有更细的块级判断。
    """
    path = entry["original_path"]
    kind, value = current_shape(path)
    if entry.get("link_after") is not None:
        if kind == "symlink" and value == entry["link_after"]:
            return None
        return "当前是 %s（期望符号链接 -> %s）" % (kind, entry["link_after"])
    if entry.get("sha256_after_apply") is not None:
        if kind == "file" and value == entry["sha256_after_apply"]:
            return None
        return "当前 sha256=%s，与安装后记录 %s 不一致" % (value or kind, entry["sha256_after_apply"][:12])
    # 安装后为「不存在」：本入口删掉过它（历史副本清理）
    if kind == "absent":
        return None
    return "当前是 %s，但安装后本应不存在" % kind


def _entry_created_dirs(entry):
    dirs = list(entry.get("created_dirs") or [])
    if not dirs and entry.get("created_dir"):
        dirs = [entry["created_dir"]]
    return dirs


def restore_boundary_error(entry):
    """检查还原路径的祖先目录与受管块/JSON 软链边界。

    这类越界不能用 --force 绕过：顺着父目录软链删除或覆盖会改到外部目录里的文件。
    """
    target = entry["original_path"]
    bad = symlink_ancestor(target)
    if bad:
        return "%s 的父目录 %s 是符号链接（-> %s），拒绝还原到外部目录" % (
            target, bad, os.readlink(bad))
    if entry["kind"] in ("config_block", "json_hook") and os.path.islink(target):
        return "%s 是符号链接（-> %s），拒绝顺着链接改写外部文件" % (
            target, os.readlink(target))
    for created in _entry_created_dirs(entry):
        if os.path.islink(created):
            return "目录 %s 是符号链接（-> %s），拒绝还原操作" % (
                created, os.readlink(created))
        bad_created = symlink_ancestor(created)
        if bad_created:
            return "目录 %s 的父目录 %s 是符号链接（-> %s），拒绝还原操作" % (
                created, bad_created, os.readlink(bad_created))
    return None


RESTORE_OK = "restored"
RESTORE_SKIPPED = "skipped"
RESTORE_FAILED = "failed"
SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


def _is_valid_sha256(value):
    return isinstance(value, str) and bool(SHA256_HEX_RE.match(value))


def restore_config_block(entry, path, force, log, *, dry_run=False, journal=None):
    abs_path = os.path.abspath(path)
    bad = symlink_ancestor(abs_path)
    if bad:
        log("    失败：%s 的父目录 %s 是符号链接（-> %s），拒绝还原到外部目录"
            % (path, bad, os.readlink(bad)))
        return RESTORE_FAILED
    if os.path.islink(abs_path):
        log("    失败：%s 是符号链接（-> %s），拒绝顺着链接改写外部文件"
            % (path, os.readlink(abs_path)))
        return RESTORE_FAILED
    parent = os.path.dirname(abs_path)
    name = os.path.basename(abs_path)
    block = entry["block"]
    try:
        with open_safe_dir(parent, create=False) as (dir_fd, _):
            try:
                st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
                if stat.S_ISLNK(st.st_mode):
                    log("    失败：%s 是符号链接（-> %s），拒绝顺着链接改写外部文件"
                        % (path, os.readlink(name, dir_fd=dir_fd)))
                    return RESTORE_FAILED
                if not stat.S_ISREG(st.st_mode):
                    log("    失败：文件不是普通文件")
                    return RESTORE_FAILED
                raw_bytes, _ = read_file_in_dir(dir_fd, name)
                text = raw_bytes.decode("utf-8")
            except FileNotFoundError:
                log("    文件已不存在，跳过")
                return RESTORE_SKIPPED
            lines = text.splitlines()
            if lines.count(block["begin"]) > 1 or lines.count(block["end"]) > 1:
                log("    跳过：受管块标记重复")
                return RESTORE_SKIPPED
            body = extract_block(text, block["begin"], block["end"])
            if body is None:
                log("    受管块已不在文件里，无需回滚")
                return RESTORE_SKIPPED
            if block.get("applied_body") is not None and body != block["applied_body"] and not force:
                log("    块内容与安装后记录不一致（安装后被改过），跳过；确认要覆盖再加 --force")
                return RESTORE_SKIPPED
            raw_lines = text.splitlines(keepends=True)
            start = lines.index(block["begin"])
            stop = lines.index(block["end"], start + 1)
            if block["previous_body"] is None:
                cut_to = stop + 1
                if block.get("inserted_blank_after") and cut_to < len(lines) and not lines[cut_to].strip():
                    cut_to += 1  # 连同当初为它插入的那个空行一起撤掉
                del raw_lines[start:cut_to]
                log("    删除受管块（安装前它不存在）")
            else:
                newline = "\r\n" if raw_lines[start].endswith("\r\n") else "\n"
                raw_lines[start + 1:stop] = [line + newline for line in block["previous_body"].split("\n")]
                log("    回滚受管块到安装前的正文")
            if dry_run:
                return RESTORE_OK
            updated = "".join(raw_lines).encode("utf-8")
            # Undo an added line terminator only when the exact original is proven.
            if updated.endswith(b"\n"):
                trim = 2 if updated.endswith(b"\r\n") else 1
                if hashlib.sha256(updated[:-trim]).hexdigest() == entry.get("sha256"):
                    updated = updated[:-trim]
            remove = not entry["existed"] and not updated
            with journal(entry, raw_bytes, None if remove else updated) if journal else contextlib.nullcontext():
                if remove:
                    require_unchanged(dir_fd, name, raw_bytes)
                    safe_unlink_in_dir(dir_fd, name, expect_symlink=False)
                else:
                    atomic_write_in_dir(
                        dir_fd, name, updated, allow_replace_symlink=False, prefix=".aiwb-restore-",
                        expected=raw_bytes if journal else _UNSET,
                    )
        if remove:
            safe_rmdir_empty(reversed(_entry_created_dirs(entry)), log)
    except FileNotFoundError:
        log("    文件已不存在，跳过")
        return RESTORE_SKIPPED
    except (OSError, RuntimeError, UnicodeDecodeError, ValueError) as exc:
        log("    失败：%s" % exc)
        return RESTORE_FAILED
    return RESTORE_OK


def claude_hook_restore_state(entry):
    path = entry['original_path']
    try:
        data, raw = read_claude_settings(path)
    except (OSError, ValueError) as exc:
        return None, 'cannot inspect settings: %s' % exc
    meta = entry['json_hook']
    action = meta.get('action', 'add')
    group = meta['group']
    command = group['hooks'][0]['command']
    groups = data.get('hooks', {}).get('PreToolUse', [])
    matches = [g for g in groups if any(h.get('command') == command for h in g.get('hooks', []))]
    if action == 'remove':
        if not meta.get('applied'):
            if len(matches) == 1 and matches[0] == group:
                return (data, raw, matches), None
            return None, 'incomplete hook removal requires manual inspection'
        if matches:
            return None, 'hook registration was re-added after removal; inspect manually'
        return (data, raw, matches), None
    if not meta.get('applied'):
        if not matches:
            return (data, raw, matches), None
        return None, 'incomplete hook write requires manual inspection'
    if len(matches) != 1 or matches[0] != group:
        return None, 'managed hook is missing, modified, or duplicated'
    return (data, raw, matches), None


def restore_claude_hook(entry):
    state, error = claude_hook_restore_state(entry)
    if error:
        print('    跳过：%s' % error)
        return RESTORE_FAILED
    data, raw, matches = state
    meta = entry['json_hook']
    action = meta.get('action', 'add')
    path = entry['original_path']
    if action == 'remove':
        if not meta.get('applied'):
            print('    移除未写入，无需变更设置')
            return RESTORE_OK
        pre_list = data.setdefault('hooks', {}).setdefault('PreToolUse', [])
        index = meta.get('index')
        if isinstance(index, int) and 0 <= index <= len(pre_list):
            pre_list.insert(index, meta['group'])
        else:
            pre_list.append(meta['group'])
        try:
            write_claude_settings(path, data, raw)
        except (OSError, ValueError, RuntimeError) as exc:
            print('    跳过：%s' % exc)
            return RESTORE_FAILED
        print('    已恢复被移除的受管 hook；保留其余设置')
        return RESTORE_OK
    if not matches:
        print('    注册未写入，无需变更设置')
        return RESTORE_OK
    groups = data['hooks']['PreToolUse']
    groups.remove(matches[0])
    if not groups and meta['created_event']:
        del data['hooks']['PreToolUse']
    if not data['hooks'] and meta['created_hooks']:
        del data['hooks']
    try:
        if not entry['existed'] and not data:
            abs_path = os.path.abspath(path)
            with open_safe_dir(os.path.dirname(abs_path), create=False) as (dir_fd, _):
                current_bytes, _ = read_file_in_dir(dir_fd, os.path.basename(abs_path))
                if current_bytes.decode('utf-8') != raw:
                    raise RuntimeError('settings changed during restore')
                safe_unlink_in_dir(dir_fd, os.path.basename(abs_path),
                                   display_path=path, expect_symlink=False)
            safe_rmdir_empty(reversed(_entry_created_dirs(entry)))
        else:
            write_claude_settings(path, data, raw)
    except (OSError, ValueError, RuntimeError) as exc:
        print('    跳过：%s' % exc)
        return RESTORE_FAILED
    print('    已移除受管 hook；保留其余设置')
    return RESTORE_OK


def cmd_restore(args):
    try:
        ensure_state_boundary(require_backup=True)
    except RuntimeError as exc:
        print("错误：状态或备份目录边界检查失败：%s" % exc, file=sys.stderr)
        return 1
    abs_root = os.path.abspath(BACKUP_ROOT)
    path = os.path.abspath(os.path.join(abs_root, args.backup))
    if os.path.dirname(path) != abs_root or args.backup in (".", "..") or os.sep in args.backup:
        die("非法备份名：%s" % args.backup)
    if os.path.islink(path) or symlink_ancestor(path):
        print("错误：备份目录 %s 命中符号链接边界，拒绝回滚" % path, file=sys.stderr)
        return 1
    manifest_path = os.path.join(path, "manifest.json")
    if os.path.islink(manifest_path):
        print("错误：备份清单 %s 是符号链接，拒绝回滚" % manifest_path, file=sys.stderr)
        return 1
    try:
        with open_safe_dir(path, create=False) as (bdir_fd, _):
            raw_manifest, _ = read_file_in_dir(bdir_fd, "manifest.json")
    except (FileNotFoundError, OSError, RuntimeError):
        available = sorted(os.listdir(BACKUP_ROOT)) if os.path.isdir(BACKUP_ROOT) and not os.path.islink(BACKUP_ROOT) else []
        die("找不到备份 %s；现有备份：%s" % (manifest_path, available))
    manifest = json.loads(raw_manifest.decode("utf-8"))
    if manifest.get("version") != MANIFEST_VERSION:
        die("备份 %s 是 v%s 格式，本版 restore 只认 v%d（旧备份请手工比对）"
            % (args.backup, manifest.get("version", 1), MANIFEST_VERSION))
    entries = manifest["entries"]
    print("从 %s 还原 %d 条写入记录%s" % (path, len(entries),
                                        "（--dry-run，只预览）" if args.dry_run else ""))
    state = load_state()
    done = skipped = failed = 0
    hook_restore_failed = False
    boundary_failed = False
    restore_failed = False
    hook_components = {e['component'].rsplit(':', 1)[0] for e in entries
                       if e.get('kind') == 'json_hook' and e.get('component')}
    blocked_hook_scripts = set()
    blocked_hook_registrations = set()
    for entry in reversed(entries):  # 后写的先撤，顺序与 apply 相反
        target = entry["original_path"]
        component = entry.get('component') or ''
        if component in blocked_hook_scripts:
            print('  [%s] 跳过：受管 hook 仍存在，保留其脚本' % component)
            skipped += 1
            hook_restore_failed = True
            continue
        if component in blocked_hook_registrations:
            print('  [%s] 跳过：受管 hook 脚本未恢复，保留当前设置' % component)
            skipped += 1
            hook_restore_failed = True
            continue
        print("  [%s] %s" % (entry.get("component") or "?", target))
        boundary_reason = restore_boundary_error(entry)
        if boundary_reason:
            print("    记录：kind=%s 安装前%s / 当前=越界未读取"
                  % (entry["kind"], "存在" if entry["existed"] else "不存在"))
            print("    跳过：%s；请人工核对（--force 不接管此条目）" % boundary_reason)
            skipped += 1
            boundary_failed = True
            if entry['kind'] == 'json_hook':
                blocked_hook_scripts.add(component.rsplit(':', 1)[0] + ':script')
                hook_restore_failed = True
            elif component.endswith(':script') and component.rsplit(':', 1)[0] in hook_components:
                blocked_hook_registrations.add(component.rsplit(':', 1)[0] + ':registration')
                hook_restore_failed = True
            continue
        try:
            kind, value = current_shape(target)
        except (OSError, RuntimeError) as exc:
            print("    失败：无法检查当前目标：%s" % exc)
            failed += 1
            restore_failed = True
            if entry['kind'] == 'json_hook':
                blocked_hook_scripts.add(component.rsplit(':', 1)[0] + ':script')
                hook_restore_failed = True
            elif component.endswith(':script') and component.rsplit(':', 1)[0] in hook_components:
                blocked_hook_registrations.add(component.rsplit(':', 1)[0] + ':registration')
                hook_restore_failed = True
            continue
        print("    记录：kind=%s 安装前%s / 当前=%s"
              % (entry["kind"], "存在" if entry["existed"] else "不存在", kind))
        # 受管块用块级判断：文件整体 sha 一变（用户在别处加了行）就跳过的话，
        # 「保留安装后新增内容」与「撤销受管块」这两件事会互相打架。
        block_scoped = entry["kind"] == "config_block" and entry["existed"]
        try:
            if entry['kind'] == 'json_hook':
                _state, reason = claude_hook_restore_state(entry)
            else:
                reason = None if block_scoped else restore_guard(entry)
        except (OSError, RuntimeError, UnicodeDecodeError, ValueError) as exc:
            print("    失败：无法核对当前目标：%s" % exc)
            failed += 1
            restore_failed = True
            if entry['kind'] == 'json_hook':
                blocked_hook_scripts.add(component.rsplit(':', 1)[0] + ':script')
                hook_restore_failed = True
            elif component.endswith(':script') and component.rsplit(':', 1)[0] in hook_components:
                blocked_hook_registrations.add(component.rsplit(':', 1)[0] + ':registration')
                hook_restore_failed = True
            continue
        if reason and (not args.force or entry['kind'] == 'json_hook'):
            if entry['kind'] == 'json_hook':
                print('    跳过：%s；请人工核对（--force 不接管此条目）' % reason)
            else:
                print("    跳过：%s；确认要覆盖再加 --force" % reason)
            skipped += 1
            if entry['kind'] == 'json_hook':
                blocked_hook_scripts.add(component.rsplit(':', 1)[0] + ':script')
                hook_restore_failed = True
            elif component == 'claude-confirm:script' or (component.endswith(':script') and component.rsplit(':', 1)[0] in hook_components):
                if component.endswith(':script') and component.rsplit(':', 1)[0] in hook_components:
                    blocked_hook_registrations.add(component.rsplit(':', 1)[0] + ':registration')
                hook_restore_failed = True
            continue
        if args.dry_run:
            _payload, backup_err = load_verified_restore_backup(entry, path)
            if backup_err:
                print("    失败：%s" % backup_err)
                failed += 1
                restore_failed = True
                if component.endswith(':script') and component.rsplit(':', 1)[0] in hook_components:
                    blocked_hook_registrations.add(component.rsplit(':', 1)[0] + ':registration')
                    hook_restore_failed = True
                continue
            print("    将执行：%s" % restore_intent(entry))
            continue
        outcome = apply_restore(entry, path, args.force)
        if outcome == RESTORE_OK:
            done += 1
            # 首装的撤销要销号；更新的回滚要把上一版记录放回去 ——
            # 一律销号的话，「装 v1 → 更新 v2 → 回滚」之后 v1 就成了「不是本入口装的」。
            before = entry.get("state_before") or {}
            if before:
                state.setdefault("components", {}).update(before)
                print("    安装记录回到上一版（%s）" % ", ".join(sorted(before)))
            elif entry.get("component"):
                state.get("components", {}).pop(entry["component"], None)
        elif outcome == RESTORE_SKIPPED:
            skipped += 1
            if component.endswith(':script') and component.rsplit(':', 1)[0] in hook_components:
                blocked_hook_registrations.add(component.rsplit(':', 1)[0] + ':registration')
                hook_restore_failed = True
        else:
            failed += 1
            restore_failed = True
            if restore_boundary_error(entry):
                boundary_failed = True
            if entry['kind'] == 'json_hook':
                blocked_hook_scripts.add(component.rsplit(':', 1)[0] + ':script')
                hook_restore_failed = True
            elif component.endswith(':script') and component.rsplit(':', 1)[0] in hook_components:
                blocked_hook_registrations.add(component.rsplit(':', 1)[0] + ':registration')
                hook_restore_failed = True
    if not args.dry_run:
        save_state(state)
        summary = "已还原 %d 条，跳过 %d 条" % (done, skipped)
        if failed:
            summary += "，失败 %d 条" % failed
        print("%s；安装记录同步回滚（首装的销号，更新的回到上一版）" % summary)
        print("提示：还原后再跑一次 plan，确认结论回到「未安装」而不是「被改过」")
    return 1 if (hook_restore_failed or boundary_failed or restore_failed) else 0


def load_verified_restore_backup(entry, backup_dir):
    """只读校验回滚所需的备份元信息与内容，供 --dry-run 与实际 restore 共用。"""
    if not entry.get("existed") or entry.get("kind") in ("config_block", "json_hook"):
        return None, None
    if entry.get("kind") == "symlink":
        link_target = entry.get("link_target")
        if not isinstance(link_target, str) or not link_target:
            return None, "备份清单缺少有效的 link_target 字段，保留当前目标"
        return link_target, None
    backup_file = entry.get("backup_file")
    if not isinstance(backup_file, str) or not backup_file:
        return None, "备份清单缺少 backup_file 字段，保留当前目标"
    expected_sha = entry.get("sha256")
    if not _is_valid_sha256(expected_sha):
        return None, "备份清单缺少有效的 sha256 摘要，保留当前目标不覆盖"
    try:
        with open_safe_dir(backup_dir, create=False) as (bdir_fd, _):
            raw_bytes, st = read_file_in_dir(bdir_fd, backup_file)
    except (OSError, RuntimeError) as exc:
        return None, "无法读取备份文件 %s：%s" % (backup_file, exc)
    backup_sha = hashlib.sha256(raw_bytes).hexdigest()
    if backup_sha != expected_sha:
        return None, ("备份文件 sha256=%s 与记录 %s 不一致，保留当前目标不覆盖"
                      % (backup_sha[:12], expected_sha[:12]))
    return (raw_bytes, st, expected_sha), None


def restore_intent(entry):
    if entry['kind'] == 'json_hook':
        if entry.get('json_hook', {}).get('action') == 'remove':
            return '恢复被移除的受管 hook 条目，保留其余 JSON 设置'
        return '只移除受管 hook 条目，保留其余 JSON 设置'
    if entry["kind"] == "config_block":
        return "只回滚受管块（块外内容不动）"
    if not entry["existed"]:
        return "删除 %s（安装前它不存在）" % entry["original_path"]
    if entry["kind"] == "symlink":
        return "把符号链接指回 %s" % entry["link_target"]
    return "用备份文件覆盖回去（sha256=%s）" % str(entry.get("sha256") or "?")[:12]


def apply_restore(entry, backup_dir, force):
    target = entry["original_path"]

    def log(text):
        print(text)

    boundary_reason = restore_boundary_error(entry)
    if boundary_reason:
        log("    失败：%s；请人工核对（--force 不接管此条目）" % boundary_reason)
        return RESTORE_FAILED
    if entry['kind'] == 'json_hook':
        return restore_claude_hook(entry)
    if entry["kind"] == "config_block":
        if entry["existed"]:
            return restore_config_block(entry, target, force, log)
        try:
            safe_unlink(target, expect_symlink=False)
            log("    删除文件（安装前它不存在）")
            safe_rmdir_empty(reversed(_entry_created_dirs(entry)), log)
            return RESTORE_OK
        except FileNotFoundError:
            return RESTORE_SKIPPED
        except (OSError, RuntimeError) as exc:
            log("    失败：%s" % exc)
            return RESTORE_FAILED
    if not entry["existed"]:
        try:
            safe_unlink(target)
            log("    已删除（安装前它不存在）")
        except FileNotFoundError:
            pass
        except (OSError, RuntimeError) as exc:
            log("    失败：%s" % exc)
            return RESTORE_FAILED
        safe_rmdir_empty(reversed(_entry_created_dirs(entry)), log)
        return RESTORE_OK
    payload, backup_err = load_verified_restore_backup(entry, backup_dir)
    if backup_err:
        log("    失败：%s" % backup_err)
        return RESTORE_FAILED
    if entry["kind"] == "symlink":
        link_target = payload
        try:
            safe_symlink(link_target, target, allow_replace_file=True)
            log("    符号链接已指回 %s" % link_target)
            return RESTORE_OK
        except (OSError, RuntimeError) as exc:
            log("    失败：%s" % exc)
            return RESTORE_FAILED
    raw_bytes, st, expected_sha = payload
    abs_target = os.path.abspath(target)
    parent = os.path.dirname(abs_target)
    name = os.path.basename(abs_target)
    created_dirs = []
    wrote = False
    try:
        with open_safe_dir(parent, create=True) as (dir_fd, created_dirs):
            atomic_write_in_dir(
                dir_fd, name, raw_bytes,
                mode=stat.S_IMODE(st.st_mode),
                allow_replace_symlink=bool(force),
                prefix=".aiwb-restore-",
                utime_ns=(st.st_atime_ns, st.st_mtime_ns),
            )
            wrote = True
            restored_bytes, _ = read_file_in_dir(dir_fd, name)
    except (OSError, RuntimeError) as exc:
        log("    失败：%s" % exc)
        return RESTORE_FAILED
    finally:
        if not wrote and created_dirs:
            safe_rmdir_empty(reversed(created_dirs))
    restored_sha = hashlib.sha256(restored_bytes).hexdigest()
    if restored_sha != expected_sha:
        log("    失败：还原后 sha256=%s 与记录 %s 不一致" % (restored_sha[:12], expected_sha[:12]))
        return RESTORE_FAILED
    log("    已还原 sha256=%s ✓" % restored_sha[:12])
    return RESTORE_OK


def main(argv):
    parser = argparse.ArgumentParser(prog="env.py", description="个人开发环境的安装 / 更新 / 检查入口")
    subparsers = parser.add_subparsers(dest="verb")
    for verb in ("plan", "apply", "check"):
        sub = subparsers.add_parser(verb)
        sub.add_argument("--profile")
        sub.add_argument("--only", action="append", metavar="ID")
        if verb != "apply":
            sub.add_argument("--project", help="explicit project Git root for read-only Skill package verification")
            sub.add_argument("--revision", help="full AIWB source commit for project Skill packages")
        if verb != "check":
            # check 不给 --force：它的职责是如实报漂移，不是把漂移说成没事。
            sub.add_argument("--force", action="store_true",
                             help="接管「不是本入口装的 / 安装后被改过」的目标（覆盖前照常备份）")
    restore = subparsers.add_parser("restore")
    restore.add_argument("--backup", required=True)
    restore.add_argument("--dry-run", action="store_true")
    restore.add_argument("--force", action="store_true",
                         help="安装后被改过的目标也照样回滚（默认跳过并报告）")
    args = parser.parse_args(argv)
    if not args.verb:
        parser.print_help()
        return 2
    if args.verb == "restore":
        return cmd_restore(args)
    if args.verb != "apply" and (args.project is not None or args.revision is not None):
        if not all((args.project, args.revision, args.profile, args.only)) or getattr(args, "force", False):
            parser.error("project Skill mode requires --project, --revision, --profile and --only without --force")
        sys.dont_write_bytecode = True
        from project_skill_packages import run
        return run(args, REPO_ROOT, selected_components, render_skill, parse_frontmatter_text)
    return cmd_run(args, args.verb)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
