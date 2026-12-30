"""Mindustry Real Assembly & Parser Validator Bridge.

Uses the compiled Mindustry engine classes and MindustryHarness via Java
to validate generated mlog directly against Mindustry's actual LParser & LAssembler.
"""

import atexit
import base64
import os
import queue
import shutil
import subprocess
import threading
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .mindustry_discovery import (
        MindustryDiscovery,
        discover as _discover_mindustry,
    )
else:
    try:
        from .mindustry_discovery import (
            MindustryDiscovery,
            discover as _discover_mindustry,
        )
    except ImportError:  # pragma: no cover - allows running this file directly
        from mindustry_discovery import (
            MindustryDiscovery,
            discover as _discover_mindustry,
        )


class RunResult(tuple):
    """Execution result from real Mindustry LExecutor.

    Inherits from tuple (success, vars_dict, message) for 100% backwards compatibility
    with existing unpacking: ok, vars_dict, msg = run_with_mindustry(...)

    Attributes:
        success: bool - True if LExecutor executed cleanly without errors
        vars: dict[str, Union[float, str]] - Registers and user variables from LExecutor
        message: str - Execution status string (e.g. "RUN_OK:10")
        text_buffer: str - Content of processor's LExecutor.textBuffer
        messages: dict[str, str] - Content flushed to linked message blocks (e.g. message1)
        ticks: int - Total simulated scheduler ticks
        ipt: int - Current execution rate (instructions per tick)
    """

    def __new__(
        cls,
        success: bool,
        vars_dict: dict,
        message: str,
        text_buffer: str = "",
        messages: dict | None = None,
        ticks: int = 0,
        ipt: int = 0,
        displays: dict | None = None,
        graphics_buffer_size: int = 0,
        bound_unit: str | None = None,
        text_buffer_len: int | None = None,
        announce_text: str | None = None,
        toast_text: str | None = None,
        notify_text: str | None = None,
        mission_text: str | None = None,
        cutscene_active: bool | None = None,
        cutscene_hide_hud: bool | None = None,
        cutscene_zoom: float | None = None,
        cutscene_speed: float | None = None,
        cutscene_pan: tuple[float, float] | None = None,
        shake_intensity: float | None = None,
        markers_total: int | None = None,
        markers: dict | None = None,
        halted: bool | None = None,
        memory: dict | None = None,
        draw_buffer_commands: list[str] | None = None,
        display_draw_commands: dict[str, list[str]] | None = None,
    ):
        return super().__new__(cls, (success, vars_dict, message))

    def __init__(
        self,
        success: bool,
        vars_dict: dict,
        message: str,
        text_buffer: str = "",
        messages: dict | None = None,
        ticks: int = 0,
        ipt: int = 0,
        displays: dict | None = None,
        graphics_buffer_size: int = 0,
        bound_unit: str | None = None,
        text_buffer_len: int | None = None,
        announce_text: str | None = None,
        toast_text: str | None = None,
        notify_text: str | None = None,
        mission_text: str | None = None,
        cutscene_active: bool | None = None,
        cutscene_hide_hud: bool | None = None,
        cutscene_zoom: float | None = None,
        cutscene_speed: float | None = None,
        cutscene_pan: tuple[float, float] | None = None,
        shake_intensity: float | None = None,
        markers_total: int | None = None,
        markers: dict | None = None,
        halted: bool | None = None,
        memory: dict | None = None,
        draw_buffer_commands: list[str] | None = None,
        display_draw_commands: dict[str, list[str]] | None = None,
    ):
        self.success = success
        self.vars = vars_dict
        self.message = message
        self.text_buffer = text_buffer
        self.text_buffer_len = text_buffer_len if text_buffer_len is not None else len(text_buffer)
        self.messages = messages if messages is not None else {}
        self.ticks = ticks
        self.ipt = ipt
        self.displays = displays if displays is not None else {}
        self.graphics_buffer_size = graphics_buffer_size
        self.bound_unit = bound_unit
        self.announce_text = announce_text
        self.toast_text = toast_text
        self.notify_text = notify_text
        self.mission_text = mission_text
        self.cutscene_active = cutscene_active
        self.cutscene_hide_hud = cutscene_hide_hud
        self.cutscene_zoom = cutscene_zoom
        self.cutscene_speed = cutscene_speed
        self.cutscene_pan = cutscene_pan
        self.shake_intensity = shake_intensity
        self.markers_total = markers_total
        self.markers = markers if markers is not None else {}
        self.halted = halted
        self.memory = memory if memory is not None else {}
        self.draw_buffer_commands: list[str] = (
            draw_buffer_commands if draw_buffer_commands is not None else []
        )
        self.display_draw_commands: dict[str, list[str]] = (
            display_draw_commands if display_draw_commands is not None else {}
        )


_DISCOVERY: MindustryDiscovery | None = None
_CHECKED_DISCOVERY = False


def _get_discovery() -> MindustryDiscovery:
    """Return the cached, fully validated harness discovery result."""
    global _DISCOVERY, _CHECKED_DISCOVERY
    if not _CHECKED_DISCOVERY or _DISCOVERY is None:
        _DISCOVERY = _discover_mindustry()
        _CHECKED_DISCOVERY = True
    return _DISCOVERY


def _reset_mindustry_discovery() -> None:
    """Clear cached discovery results (used by tests and after rebuilding)."""
    global _DISCOVERY, _CHECKED_DISCOVERY
    _DISCOVERY = None
    _CHECKED_DISCOVERY = False


def _find_classpath() -> str | None:
    """Discover the classpath without using the cache."""
    return _discover_mindustry().classpath


def get_classpath() -> str | None:
    """Get the cached classpath if available."""
    return _get_discovery().classpath


def get_mindustry_assets() -> str | None:
    """Return the validated Mindustry assets directory, if available."""
    return _get_discovery().assets_path


def get_mindustry_unavailable_reason() -> str | None:
    """Explain why the Mindustry JVM harness cannot be used, if it cannot."""
    if not shutil.which("java"):
        return "Java runtime not found in PATH (install a JRE or add java to PATH)"
    discovery = _get_discovery()
    if discovery.available:
        return None
    return discovery.error or "Mindustry runtime classpath not available"


def is_mindustry_available() -> bool:
    """Check if Java and the Mindustry harness are available for validation."""
    return get_mindustry_unavailable_reason() is None


def _java_command(java_bin: str, classpath: str, *args: str) -> list[str]:
    """Build a Java command with the discovered assets directory attached."""
    command = [java_bin]
    assets = get_mindustry_assets()
    if assets:
        command.append(f"-Dmindustry.assets={assets}")
    command.extend(["-cp", classpath, "mindustry.test.MindustryHarness"])
    command.extend(args)
    return command


def _parse_validate_output(lines: list[str]) -> tuple[bool, str, int]:
    for line in lines:
        if line.startswith("OK:"):
            try:
                count = int(line[3:].strip())
            except ValueError:
                count = 0
            return True, "OK", count
        elif line.startswith("ERR:"):
            return False, line[4:].strip(), -1
        elif line.startswith("ERROR:"):
            return False, line[6:].strip(), -1
    err = "\n".join(lines).strip()
    return False, err or "Validation failed", -1


def _parse_run_output(lines: list[str]) -> RunResult:
    vars_dict: dict[str, float | str] = {}
    steps_msg = "OK"
    text_buffer = ""
    messages: dict[str, str] = {}
    ticks = 0
    ipt = 0
    displays: dict[str, Any] = {}
    graphics_buffer_size = 0
    bound_unit = None
    announce_text = None
    toast_text = None
    notify_text = None
    mission_text = None
    cutscene_active = None
    cutscene_hide_hud = None
    cutscene_zoom = None
    cutscene_speed = None
    cutscene_pan_x = 0.0
    cutscene_pan_y = 0.0
    has_pan = False
    shake_intensity = None
    markers_total = None
    markers: dict[int, dict[str, Any]] = {}
    halted: bool | None = None
    memory: dict[str, dict[int, object]] = {}
    draw_buffer_commands: list[str] = []
    display_draw_commands: dict[str, list[str]] = {}
    text_buffer_len: int | None = None
    has_run_ok = False
    for line in lines:
        if line.startswith("ERR:"):
            return RunResult(False, {}, line[4:].strip(), text_buffer="", messages={})
        elif line.startswith("ERROR:"):
            return RunResult(False, {}, line[6:].strip(), text_buffer="", messages={})
        elif line.startswith("RUN_OK:"):
            steps_msg = line.strip()
            has_run_ok = True
        elif line.startswith("HALTED:"):
            halted = line[7:].strip().lower() == "true"
        elif line.startswith("MEM_SLOT:"):
            payload = line[9:].strip()
            if "=" in payload:
                key_part, val_str = payload.split("=", 1)
                if ":" in key_part:
                    mname, idx_str = key_part.rsplit(":", 1)
                    try:
                        idx = int(idx_str.strip())
                    except ValueError:
                        idx = None
                    if idx is not None:
                        val_clean = val_str.strip()
                        parsed_val: object
                        try:
                            parsed_val = float(val_clean)
                        except ValueError:
                            parsed_val = val_clean
                        memory.setdefault(mname.strip(), {})[idx] = parsed_val
        elif line.startswith("TICKS:"):
            try:
                ticks = int(line[6:].strip())
            except ValueError:
                ticks = 0
        elif line.startswith("IPT:"):
            try:
                ipt = int(line[4:].strip())
            except ValueError:
                ipt = 0
        elif line.startswith("GRAPHICS_BUFFER_SIZE:"):
            try:
                graphics_buffer_size = int(line[21:].strip())
            except ValueError:
                graphics_buffer_size = 0
        elif line.startswith("DISPLAY_COMMANDS:"):
            payload = line[17:].strip()
            if "=" in payload:
                dname, count_str = payload.split("=", 1)
                try:
                    displays.setdefault(dname.strip(), {})["commands"] = int(count_str.strip())
                except ValueError:
                    pass
        elif line.startswith("DISPLAY_OPS:"):
            payload = line[12:].strip()
            if "=" in payload:
                dname, count_str = payload.split("=", 1)
                try:
                    displays.setdefault(dname.strip(), {})["operations"] = int(count_str.strip())
                except ValueError:
                    pass
        elif line.startswith("DRAW_BUFFER_CMD:"):
            draw_buffer_commands.append(line[16:].strip())
        elif line.startswith("DISPLAY_DRAW_CMD:"):
            payload = line[17:].strip()
            if "=" in payload:
                dname, cmd_str = payload.split("=", 1)
                display_draw_commands.setdefault(dname.strip(), []).append(cmd_str.strip())
        elif line.startswith("BOUND_UNIT:"):
            uval = line[11:].strip()
            bound_unit = uval if uval != "null" else None
        elif line.startswith("TEXT_BUFFER_B64:"):
            b64_str = line[16:].strip()
            try:
                text_buffer = base64.b64decode(b64_str).decode("utf-8")
            except ValueError:
                text_buffer = ""
        elif line.startswith("TEXT_BUFFER_LEN:"):
            try:
                text_buffer_len = int(line[16:].strip())
            except ValueError:
                text_buffer_len = None
        elif line.startswith("ANNOUNCE_B64:"):
            try:
                announce_text = base64.b64decode(line[13:].strip()).decode("utf-8")
            except ValueError:  # ignore malformed optional base64 field
                pass
        elif line.startswith("TOAST_B64:"):
            try:
                toast_text = base64.b64decode(line[10:].strip()).decode("utf-8")
            except ValueError:  # ignore malformed optional base64 field
                pass
        elif line.startswith("NOTIFY_B64:"):
            try:
                notify_text = base64.b64decode(line[11:].strip()).decode("utf-8")
            except ValueError:  # ignore malformed optional base64 field
                pass
        elif line.startswith("MISSION_B64:"):
            try:
                mission_text = base64.b64decode(line[12:].strip()).decode("utf-8")
            except ValueError:  # ignore malformed optional base64 field
                pass
        elif line.startswith("CUTSCENE_ACTIVE:"):
            cutscene_active = line[16:].strip().lower() == "true"
        elif line.startswith("CUTSCENE_HIDE_HUD:"):
            cutscene_hide_hud = line[18:].strip().lower() == "true"
        elif line.startswith("CUTSCENE_ZOOM:"):
            try:
                cutscene_zoom = float(line[14:].strip())
            except ValueError:
                pass
        elif line.startswith("CUTSCENE_SPEED:"):
            try:
                cutscene_speed = float(line[15:].strip())
            except ValueError:
                pass
        elif line.startswith("CUTSCENE_PAN_X:"):
            try:
                cutscene_pan_x = float(line[15:].strip())
                has_pan = True
            except ValueError:
                pass
        elif line.startswith("CUTSCENE_PAN_Y:"):
            try:
                cutscene_pan_y = float(line[15:].strip())
                has_pan = True
            except ValueError:
                pass
        elif line.startswith("RENDERER_SHAKE_INTENSITY:"):
            try:
                shake_intensity = float(line[25:].strip())
            except ValueError:
                pass
        elif line.startswith("MARKERS_TOTAL:"):
            try:
                markers_total = int(line[14:].strip())
            except ValueError:
                pass
        elif line.startswith("MARKER_EXISTS:"):
            payload = line[14:].strip()
            if "=" in payload:
                mid_str, _ = payload.split("=", 1)
                try:
                    markers.setdefault(int(mid_str.strip()), {})["exists"] = True
                except ValueError:
                    pass
        elif line.startswith("MARKER_POS:"):
            payload = line[11:].strip()
            if "=" in payload:
                mid_str, coords = payload.split("=", 1)
                try:
                    mid = int(mid_str.strip())
                    if "," in coords:
                        mx_str, my_str = coords.split(",", 1)
                        markers.setdefault(mid, {})["pos"] = (float(mx_str.strip()), float(my_str.strip()))
                except ValueError:
                    pass
        elif line.startswith("MSG_FLUSH_B64:"):
            payload = line[14:].strip()
            if "=" in payload:
                mname, mb64 = payload.split("=", 1)
                try:
                    messages[mname.strip()] = base64.b64decode(mb64.strip()).decode("utf-8")
                except ValueError:
                    messages[mname.strip()] = ""
        elif line.startswith("VAR:"):
            var_content = line[4:].strip()
            if "=" in var_content:
                var_name, var_val_str = var_content.split("=", 1)
                var_name = var_name.strip()
                var_val_str = var_val_str.strip()
                try:
                    vars_dict[var_name] = float(var_val_str)
                except ValueError:
                    vars_dict[var_name] = var_val_str

    if not has_run_ok:
        err = "\n".join(lines).strip()
        return RunResult(False, {}, err or "Execution failed without RUN_OK", text_buffer="", messages={})

    return RunResult(
        True,
        vars_dict,
        steps_msg,
        text_buffer=text_buffer,
        messages=messages,
        ticks=ticks,
        ipt=ipt,
        displays=displays,
        graphics_buffer_size=graphics_buffer_size,
        bound_unit=bound_unit,
        text_buffer_len=text_buffer_len,
        announce_text=announce_text,
        toast_text=toast_text,
        notify_text=notify_text,
        mission_text=mission_text,
        cutscene_active=cutscene_active,
        cutscene_hide_hud=cutscene_hide_hud,
        cutscene_zoom=cutscene_zoom,
        cutscene_speed=cutscene_speed,
        cutscene_pan=(cutscene_pan_x, cutscene_pan_y) if has_pan else None,
        shake_intensity=shake_intensity,
        markers_total=markers_total,
        markers=markers,
        halted=halted,
        memory=memory,
        draw_buffer_commands=draw_buffer_commands,
        display_draw_commands=display_draw_commands,
    )


def _parse_trace_output(
    lines: list[str],
) -> tuple[RunResult, list[tuple[int, int, int, int]], list[tuple[int, int, int, RunResult]]]:
    """Parse TRACE output into (final_result, pc_steps, state_snapshots)."""
    pc_steps: list[tuple[int, int, int, int]] = []
    snapshots: list[tuple[int, int, int, RunResult]] = []
    final_lines: list[str] = []
    in_state = False
    cur_meta: tuple[int, int, int] = (0, 0, 0)
    cur_block: list[str] = []

    for line in lines:
        if line.startswith("TRACE_STEP:"):
            parts = line.split(":")
            if len(parts) >= 5:
                try:
                    pc_steps.append((int(parts[1]), int(parts[2]), int(parts[3]), int(parts[4])))
                except ValueError:
                    pass
        elif line.startswith("TRACE_STATE_BEGIN:"):
            parts = line.split(":")
            try:
                cur_meta = (int(parts[1]), int(parts[2]), int(parts[3]))
            except (IndexError, ValueError):
                cur_meta = (0, 0, 0)
            cur_block = []
            in_state = True
        elif line == "TRACE_STATE_END":
            in_state = False
            step_no, tick_no, _pc_before = cur_meta
            snap_res = _parse_run_output(
                cur_block + [f"RUN_OK:{step_no}", f"TICKS:{tick_no}"]
            )
            snapshots.append((cur_meta[0], cur_meta[1], cur_meta[2], snap_res))
        elif in_state:
            cur_block.append(line)
        else:
            final_lines.append(line)

    return _parse_run_output(final_lines), pc_steps, snapshots


def _parse_schematic_output(lines: list[str]) -> dict[str, Any]:
    result: dict[str, Any] = {
        "ok": False,
        "error": None,
        "width": 0,
        "height": 0,
        "tile_count": 0,
        "tags": {},
        "tiles": [],
        "processors": {},
    }
    for line in lines:
        if line.startswith("ERR:"):
            result["error"] = line[4:].strip()
            return result
        if line.startswith("ERROR:"):
            result["error"] = line[6:].strip()
            return result
        if line.startswith("SCHEM_OK:"):
            parts = line.split(":")
            if len(parts) >= 4:
                result["ok"] = True
                result["width"] = int(parts[1])
                result["height"] = int(parts[2])
                result["tile_count"] = int(parts[3])
        elif line.startswith("SCHEM_TAG:"):
            payload = line[10:]
            if "=" in payload:
                k, vb64 = payload.split("=", 1)
                try:
                    result["tags"][k] = base64.b64decode(vb64.strip()).decode("utf-8")
                except ValueError:
                    result["tags"][k] = ""
        elif line.startswith("SCHEM_TILE:"):
            parts = line[11:].split(":")
            if len(parts) >= 4:
                result["tiles"].append(
                    {
                        "block": parts[0],
                        "x": int(parts[1]),
                        "y": int(parts[2]),
                        "rotation": int(parts[3]),
                    }
                )
        elif line.startswith("SCHEM_PROC_CODE_B64:"):
            payload = line[20:]
            if "=" in payload:
                coord, cb64 = payload.split("=", 1)
                proc = result["processors"].setdefault(coord, {"code": "", "links": []})
                try:
                    proc["code"] = base64.b64decode(cb64.strip()).decode("utf-8")
                except ValueError:
                    proc["code"] = ""
        elif line.startswith("SCHEM_PROC_LINK:"):
            payload = line[16:]
            if "=" in payload:
                coord, lspec = payload.split("=", 1)
                lparts = lspec.split(":")
                if len(lparts) >= 5:
                    proc = result["processors"].setdefault(coord, {"code": "", "links": []})
                    proc["links"].append(
                        {
                            "name": lparts[0],
                            "rel_x": int(lparts[1]),
                            "rel_y": int(lparts[2]),
                            "valid": lparts[3].lower() == "true",
                            "target_block": lparts[4],
                        }
                    )
    if not result["ok"] and result["error"] is None:
        result["error"] = "\n".join(lines).strip() or "Schematic inspection failed"
    return result


class _MindustryDaemonClient:
    """Persistent Mindustry JVM daemon client for ultra-fast validation and execution."""

    def __init__(self):
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._pid = os.getpid()
        self._failed = False
        self._leftover = b""
        self._reader: threading.Thread | None = None
        self._chunks: queue.Queue[bytes | None] = queue.Queue()

    def _ensure_started(self) -> bool:
        if os.environ.get("MLOG_DISABLE_DAEMON") == "1":
            return False

        if os.getpid() != self._pid:
            self._proc = None
            self._pid = os.getpid()
            self._failed = False
            self._leftover = b""
            self._reader = None
            self._chunks = queue.Queue()

        if self._failed:
            return False

        if self._proc is not None:
            try:
                if self._proc.poll() is None:
                    return True
            except OSError:  # treat dead/unpollable daemon as stopped
                pass
            # The previous daemon exited unexpectedly.  Close its pipes before
            # replacing it so a crashed process cannot leak file descriptors.
            self._stop()

        cp = get_classpath()
        java_bin = shutil.which("java")
        if not cp or not java_bin:
            self._failed = True
            return False

        try:
            self._chunks = queue.Queue()
            # The harness emits Java warnings on stderr during startup.  A
            # PIPE that is never drained fills up and blocks the JVM before
            # it can print READY, so discard stderr for the long-lived
            # daemon.  The one-shot fallback still captures stderr.
            self._proc = subprocess.Popen(
                _java_command(java_bin, cp, "--daemon"),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            self._reader = threading.Thread(
                target=self._reader_loop,
                args=(self._proc.stdout, self._chunks),
                daemon=True,
            )
            self._reader.start()
            buf = b""
            # Read until READY\n arrives (can take ~5-70s on cold start)
            deadline = time.time() + 120.0
            while b"READY\n" not in buf:
                rem = deadline - time.time()
                if rem <= 0:
                    self._stop()
                    self._failed = True
                    return False
                try:
                    chunk = self._next_chunk(rem)
                except queue.Empty:
                    self._stop()
                    self._failed = True
                    return False
                if chunk is None:
                    self._stop()
                    self._failed = True
                    return False
                buf = (buf + chunk).replace(b"\r\n", b"\n")
            # Discard everything up to READY\n
            idx = buf.index(b"READY\n")
            self._leftover = buf[idx + len(b"READY\n"):]
            return True
        except Exception:  # noqa: BLE001 - fall back to one-shot subprocess if daemon startup fails
            self._stop()
            self._failed = True
            return False

    @staticmethod
    def _reader_loop(stream, chunks: "queue.Queue[bytes | None]") -> None:
        """Read daemon stdout continuously without blocking the caller.

        ``select.select`` on a pipe is not portable to Windows (it raises
        OSError with WinError 10093), so a daemon thread feeds chunks into a
        queue instead.
        """
        try:
            fd = stream.fileno()
            while True:
                chunk = os.read(fd, 4096)
                if not chunk:
                    break
                chunks.put(chunk)
        except OSError:  # pipe closed or daemon exited during background read
            pass
        finally:
            chunks.put(None)

    def _next_chunk(self, timeout_sec: float) -> bytes | None:
        """Return the next stdout chunk (None on EOF); raise on timeout."""
        return self._chunks.get(timeout=max(0.001, timeout_sec))

    @staticmethod
    def _terminate_process(proc) -> None:
        """Terminate a process, escalating to kill and always reaping it."""
        try:
            if proc.poll() is not None:
                return
        except OSError:  # best-effort daemon process teardown
            pass

        try:
            proc.terminate()
            proc.wait(timeout=1.0)
            return
        except (OSError, subprocess.SubprocessError):  # escalate to kill on termination failure
            pass

        try:
            proc.kill()
        except OSError:  # process may already have exited
            pass
        try:
            proc.wait(timeout=1.0)
        except (OSError, subprocess.SubprocessError):  # best-effort reap during teardown
            pass

    def _stop(self):
        self._leftover = b""
        self._reader = None
        self._chunks = queue.Queue()
        proc = self._proc
        if proc:
            if proc.stdin:
                try:
                    proc.stdin.write(b"EXIT\n")
                    proc.stdin.flush()
                except (OSError, ValueError):  # best-effort graceful exit signal
                    pass
            self._terminate_process(proc)
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream:
                    try:
                        stream.close()
                    except (OSError, ValueError):  # best-effort pipe cleanup
                        pass
            self._proc = None

    def _read_response(self, timeout_sec: float) -> tuple[list[str] | None, bool]:
        deadline = time.time() + timeout_sec
        sentinel = b"<<<END_RESULT>>>\n"
        buf = self._leftover
        self._leftover = b""
        while sentinel not in buf:
            remaining = deadline - time.time()
            if remaining <= 0:
                self._stop()
                return None, True
            try:
                chunk = self._next_chunk(remaining)
            except queue.Empty:
                self._stop()
                return None, True
            if chunk is None:
                self._stop()
                return None, False
            buf = (buf + chunk).replace(b"\r\n", b"\n")

        idx = buf.index(sentinel)
        result_bytes = buf[:idx]
        self._leftover = buf[idx + len(sentinel):]
        text = result_bytes.decode("utf-8", errors="replace")
        lines = [l.strip("\r") for l in text.split("\n")]
        if lines and lines[-1] == "":
            lines.pop()
        return lines, False

    def validate(self, mlog_text: str, timeout_sec: float = 30.0) -> tuple[bool, str, int] | None:
        with self._lock:
            if not self._ensure_started() or self._proc is None or self._proc.stdin is None:
                return None
            try:
                b64 = base64.b64encode(mlog_text.encode("utf-8")).decode("ascii")
                cmd = f"VALIDATE logic {b64}\n".encode()
                self._proc.stdin.write(cmd)
                self._proc.stdin.flush()
                lines, timed_out = self._read_response(timeout_sec)
                if timed_out:
                    return False, f"Validation timed out after {timeout_sec}s", -1
                if lines is None:
                    return None
                return _parse_validate_output(lines)
            except Exception:  # noqa: BLE001 - stop failed daemon and fall back to one-shot subprocess
                self._stop()
                return None

    def run(self, mlog_text: str, max_steps: int = 1000, timeout_sec: float = 30.0) -> RunResult | None:
        with self._lock:
            if not self._ensure_started() or self._proc is None or self._proc.stdin is None:
                return None
            try:
                b64 = base64.b64encode(mlog_text.encode("utf-8")).decode("ascii")
                cmd = f"RUN {max_steps} logic {b64}\n".encode()
                self._proc.stdin.write(cmd)
                self._proc.stdin.flush()
                lines, timed_out = self._read_response(timeout_sec)
                if timed_out:
                    return RunResult(False, {}, f"Execution timed out after {timeout_sec}s", text_buffer="", messages={})
                if lines is None:
                    return None
                return _parse_run_output(lines)
            except Exception:  # noqa: BLE001 - stop failed daemon and fall back to one-shot subprocess
                self._stop()
                return None

    def trace(
        self, mlog_text: str, max_steps: int = 1000, timeout_sec: float = 30.0
    ) -> tuple[RunResult, list[tuple[int, int, int, int]], list[tuple[int, int, int, RunResult]]] | None:
        with self._lock:
            if not self._ensure_started() or self._proc is None or self._proc.stdin is None:
                return None
            try:
                b64 = base64.b64encode(mlog_text.encode("utf-8")).decode("ascii")
                cmd = f"TRACE {max_steps} logic {b64}\n".encode()
                self._proc.stdin.write(cmd)
                self._proc.stdin.flush()
                lines, timed_out = self._read_response(timeout_sec)
                if timed_out:
                    return (
                        RunResult(False, {}, f"Execution timed out after {timeout_sec}s", text_buffer="", messages={}),
                        [],
                        [],
                    )
                if lines is None:
                    return None
                return _parse_trace_output(lines)
            except Exception:  # noqa: BLE001 - stop failed daemon and fall back to one-shot subprocess
                self._stop()
                return None

    def run_ex(
        self,
        mlog_text: str,
        *,
        max_ticks: int = 100,
        max_steps: int = 10000,
        ipt: int | None = None,
        processor: str = "logic",
        trace: bool = False,
        timeout_sec: float = 30.0,
    ) -> tuple[RunResult, list[tuple[int, int, int, int]], list[tuple[int, int, int, RunResult]]] | None:
        with self._lock:
            if not self._ensure_started() or self._proc is None or self._proc.stdin is None:
                return None
            try:
                b64 = base64.b64encode(mlog_text.encode("utf-8")).decode("ascii")
                ipt_arg = ipt if ipt is not None and ipt > 0 else -1
                trace_flag = 1 if trace else 0
                cmd = f"RUN_EX {max_ticks} {max_steps} {ipt_arg} {processor} {trace_flag} {b64}\n".encode()
                self._proc.stdin.write(cmd)
                self._proc.stdin.flush()
                lines, timed_out = self._read_response(timeout_sec)
                if timed_out:
                    return (
                        RunResult(False, {}, f"Execution timed out after {timeout_sec}s", text_buffer="", messages={}),
                        [],
                        [],
                    )
                if lines is None:
                    return None
                if trace:
                    return _parse_trace_output(lines)
                return _parse_run_output(lines), [], []
            except Exception:  # noqa: BLE001 - stop failed daemon and fall back to one-shot subprocess
                self._stop()
                return None

    def read_schematic(
        self, b64_text: str, *, timeout_sec: float = 30.0
    ) -> dict[str, Any] | None:
        with self._lock:
            if not self._ensure_started() or self._proc is None or self._proc.stdin is None:
                return None
            try:
                cmd = f"READ_SCHEMATIC {b64_text.strip()}\n".encode("ascii")
                self._proc.stdin.write(cmd)
                self._proc.stdin.flush()
                lines, timed_out = self._read_response(timeout_sec)
                if timed_out:
                    return {"ok": False, "error": f"Schematic inspection timed out after {timeout_sec}s"}
                if lines is None:
                    return None
                return _parse_schematic_output(lines)
            except Exception:  # noqa: BLE001 - stop failed daemon and fall back to one-shot subprocess
                self._stop()
                return None


_DAEMON = _MindustryDaemonClient()
atexit.register(_DAEMON._stop)


def stop_mindustry_daemon() -> None:
    """Explicitly stop the persistent Mindustry JVM daemon if running."""
    _DAEMON._stop()


def validate_with_mindustry(
    mlog_text: str, timeout_sec: float = 30.0
) -> tuple[bool, str, int]:
    """Validate mlog text using Mindustry's actual LParser and LAssembler.

    Returns:
        (is_valid: bool, message: str, instruction_count: int)
    """
    reason = get_mindustry_unavailable_reason()
    if reason:
        return False, reason, -1

    cp = get_classpath()
    java_bin = shutil.which("java")
    if not cp or not java_bin:
        return False, "Mindustry runtime classpath not available", -1

    # Try fast persistent daemon first
    res = _DAEMON.validate(mlog_text, timeout_sec=timeout_sec)
    if res is not None:
        return res

    # Fallback to one-shot subprocess
    try:
        proc = subprocess.run(
            _java_command(java_bin, cp),
            input=mlog_text,
            text=True,
            capture_output=True,
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False, f"Validation timed out after {timeout_sec}s", -1
    except Exception as e:  # noqa: BLE001 - preserve Subprocess error contract for one-shot fallback
        return False, f"Subprocess error: {e}", -1

    if proc.returncode == 0:
        return _parse_validate_output(proc.stdout.splitlines())
    else:
        err = proc.stderr.strip()
        if not err:
            err = proc.stdout.strip()
        return False, err or f"Exited with return code {proc.returncode}", -1


def run_with_mindustry(
    mlog_text: str, max_steps: int = 1000, timeout_sec: float = 30.0
) -> RunResult:
    """Execute mlog text using Mindustry's actual LAssembler and LExecutor.

    Returns:
        RunResult (subclass of tuple[bool, dict, str]):
            - Unpacks as (success, vars_dict, message) for backwards compatibility
            - result.text_buffer: processor textBuffer string
            - result.messages: dict of flushed message block contents (e.g. {"message1": "..."})
    """
    reason = get_mindustry_unavailable_reason()
    if reason:
        return RunResult(False, {}, reason, text_buffer="", messages={})

    cp = get_classpath()
    java_bin = shutil.which("java")
    if not cp or not java_bin:
        return RunResult(False, {}, "Mindustry runtime classpath not available", text_buffer="", messages={})

    # Try fast persistent daemon first
    res = _DAEMON.run(mlog_text, max_steps=max_steps, timeout_sec=timeout_sec)
    if res is not None:
        return res

    # Fallback to one-shot subprocess
    try:
        proc = subprocess.run(
            _java_command(java_bin, cp, "--run", str(max_steps)),
            input=mlog_text,
            text=True,
            capture_output=True,
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return RunResult(False, {}, f"Execution timed out after {timeout_sec}s", text_buffer="", messages={})
    except Exception as e:  # noqa: BLE001 - preserve Subprocess error contract for one-shot fallback
        return RunResult(False, {}, f"Subprocess error: {e}", text_buffer="", messages={})

    if proc.returncode == 0:
        return _parse_run_output(proc.stdout.splitlines())
    else:
        err = proc.stderr.strip()
        if not err:
            err = proc.stdout.strip()
        return RunResult(False, {}, err or f"Exited with return code {proc.returncode}", text_buffer="", messages={})


def trace_with_mindustry(
    mlog_text: str, max_steps: int = 1000, timeout_sec: float = 30.0
) -> tuple[RunResult, list[tuple[int, int, int, int]], list[tuple[int, int, int, RunResult]]]:
    """Execute mlog text on Mindustry LExecutor and collect observable execution trace."""
    reason = get_mindustry_unavailable_reason()
    if reason:
        return RunResult(False, {}, reason, text_buffer="", messages={}), [], []

    cp = get_classpath()
    java_bin = shutil.which("java")
    if not cp or not java_bin:
        return (
            RunResult(False, {}, "Mindustry runtime classpath not available", text_buffer="", messages={}),
            [],
            [],
        )

    res = _DAEMON.trace(mlog_text, max_steps=max_steps, timeout_sec=timeout_sec)
    if res is not None:
        return res

    try:
        proc = subprocess.run(
            _java_command(java_bin, cp, "--trace", str(max_steps)),
            input=mlog_text,
            text=True,
            capture_output=True,
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return (
            RunResult(False, {}, f"Execution timed out after {timeout_sec}s", text_buffer="", messages={}),
            [],
            [],
        )
    except Exception as e:  # noqa: BLE001 - preserve Subprocess error contract for one-shot fallback
        return RunResult(False, {}, f"Subprocess error: {e}", text_buffer="", messages={}), [], []

    if proc.returncode == 0:
        return _parse_trace_output(proc.stdout.splitlines())
    err = proc.stderr.strip() or proc.stdout.strip()
    return (
        RunResult(False, {}, err or f"Exited with return code {proc.returncode}", text_buffer="", messages={}),
        [],
        [],
    )


def run_with_mindustry_ex(
    mlog_text: str,
    *,
    max_ticks: int = 100,
    max_steps: int = 10000,
    ipt: int | None = None,
    processor: str = "logic",
    trace: bool = False,
    timeout_sec: float = 30.0,
) -> tuple[RunResult, list[tuple[int, int, int, int]], list[tuple[int, int, int, RunResult]]]:
    """Execute mlog text on real Mindustry LExecutor with tick, IPT, processor, and trace controls."""
    reason = get_mindustry_unavailable_reason()
    if reason:
        return RunResult(False, {}, reason, text_buffer="", messages={}), [], []

    cp = get_classpath()
    java_bin = shutil.which("java")
    if not cp or not java_bin:
        return (
            RunResult(False, {}, "Mindustry runtime classpath not available", text_buffer="", messages={}),
            [],
            [],
        )

    res = _DAEMON.run_ex(
        mlog_text,
        max_ticks=max_ticks,
        max_steps=max_steps,
        ipt=ipt,
        processor=processor,
        trace=trace,
        timeout_sec=timeout_sec,
    )
    if res is not None:
        return res

    cli_args = [
        "--trace" if trace else "--run",
        str(max_steps),
        "--ticks",
        str(max_ticks),
        "--processor",
        processor,
    ]
    if ipt is not None and ipt > 0:
        cli_args.extend(["--ipt", str(ipt)])

    try:
        proc = subprocess.run(
            _java_command(java_bin, cp, *cli_args),
            input=mlog_text,
            text=True,
            capture_output=True,
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return (
            RunResult(False, {}, f"Execution timed out after {timeout_sec}s", text_buffer="", messages={}),
            [],
            [],
        )
    except Exception as e:  # noqa: BLE001 - preserve error contract for one-shot fallback
        return RunResult(False, {}, f"Subprocess error: {e}", text_buffer="", messages={}), [], []

    if proc.returncode == 0:
        lines = proc.stdout.splitlines()
        if trace:
            return _parse_trace_output(lines)
        return _parse_run_output(lines), [], []
    err = proc.stderr.strip() or proc.stdout.strip()
    return (
        RunResult(False, {}, err or f"Exited with return code {proc.returncode}", text_buffer="", messages={}),
        [],
        [],
    )


def inspect_schematic_with_mindustry(
    schematic_data: str | bytes,
    timeout_sec: float = 30.0,
) -> dict[str, Any]:
    """Read and place a ``.msch`` schematic inside the real Mindustry JVM engine."""
    reason = get_mindustry_unavailable_reason()
    if reason:
        return {"ok": False, "error": reason}

    cp = get_classpath()
    java_bin = shutil.which("java")
    if not cp or not java_bin:
        return {"ok": False, "error": "Mindustry runtime classpath not available"}

    b64_text = (
        base64.b64encode(schematic_data).decode("ascii")
        if isinstance(schematic_data, (bytes, bytearray))
        else schematic_data.strip()
    )

    res = _DAEMON.read_schematic(b64_text, timeout_sec=timeout_sec)
    if res is not None:
        return res

    try:
        proc = subprocess.run(
            _java_command(java_bin, cp, "--read-schematic"),
            input=b64_text + "\n",
            text=True,
            capture_output=True,
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"Schematic inspection timed out after {timeout_sec}s"}
    except Exception as e:  # noqa: BLE001 - preserve error contract for one-shot fallback
        return {"ok": False, "error": f"Subprocess error: {e}"}

    if proc.returncode == 0:
        return _parse_schematic_output(proc.stdout.splitlines())
    err = proc.stderr.strip() or proc.stdout.strip()
    return {"ok": False, "error": err or f"Exited with return code {proc.returncode}"}



if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1:
        with open(sys.argv[1], "r", encoding="utf-8") as f:
            content = f.read()
    else:
        content = sys.stdin.read()

    valid, msg, count = validate_with_mindustry(content)
    if valid:
        print(f"VALID: {count} instructions assembled successfully")
        sys.exit(0)
    else:
        print(f"INVALID: {msg}", file=sys.stderr)
        sys.exit(1)
