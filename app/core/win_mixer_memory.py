"""Per-device Windows Volume Mixer persistence for BoTube's own process audio session.

Design invariants:
- Pure Python stdlib (`ctypes` + Windows Core Audio COM): zero extra packages and zero
  eager imports of heavy network/AI libraries.
- Strictly scoped to `os.getpid()` sessions via `IAudioSessionEnumerator`: NEVER touches
  system master volume, NEVER touches other apps, and NEVER creates phantom sessions.
- Per-device persistence (`storage/win-mixer-volume.json`) keyed by stable WASAPI
  endpoint ID, so speakers, headphones, and USB DACs each keep their own level.
- Never fights manual user adjustments or Windows persistence: restores ONLY once per
  device per run, and ONLY when Windows reset BoTube's session to default (100% unmuted)
  while the saved level for that exact device was lower or muted.
"""
from __future__ import annotations

import ctypes
from ctypes import POINTER, byref, c_float, c_int, c_uint32, c_void_p, c_wchar_p
import json
import logging
import math
import os
from pathlib import Path
import sys
import threading
import time
from typing import Protocol
import uuid

from core.subtitle_persistence import atomic_bytes

logger = logging.getLogger(__name__)


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_uuid(cls, value: str) -> "_GUID":
        u = uuid.UUID(value)
        raw = u.bytes_le
        return cls.from_buffer_copy(raw)


_CLSID_MMDEVICE_ENUMERATOR = _GUID.from_uuid("BCDE0395-E52F-467C-8E3D-C4579291692E")
_IID_IMMDEVICE_ENUMERATOR = _GUID.from_uuid("A95664D2-9614-4F35-A746-DE8DB63617E6")
_IID_IAUDIO_SESSION_MANAGER2 = _GUID.from_uuid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F")
_IID_IAUDIO_SESSION_CONTROL2 = _GUID.from_uuid("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D")
_IID_ISIMPLE_AUDIO_VOLUME = _GUID.from_uuid("87CE5498-68D6-44E5-9215-6DA47EF883D8")

_CLSCTX_ALL = 0x17
_COINIT_APARTMENTTHREADED = 0x2
_S_OK = 0
_S_FALSE = 1
_RPC_E_CHANGED_MODE = -2147417850  # 0x80010106 signed 32-bit
_E_RENDER = 0
_DEVICE_STATE_ACTIVE = 0x1


def _com_vcall(ptr: c_void_p, index: int, restype, *argtypes):
    """Build a ctypes WINFUNCTYPE callable for slot `index` in COM object `ptr`'s vtable."""
    vtable_ptr = ctypes.cast(ptr, POINTER(POINTER(c_void_p))).contents
    fn_addr = vtable_ptr[index]
    proto = ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)
    return proto(fn_addr)


def _com_release(ptr: c_void_p | None) -> None:
    if ptr and ptr.value:
        try:
            _com_vcall(ptr, 2, ctypes.c_ulong)(ptr)
        except Exception:
            pass


class MixerSessionBackend(Protocol):
    """Protocol for reading/writing BoTube's own process Windows Volume Mixer sessions."""

    def read_process_sessions(self, pid: int) -> dict[str, tuple[float, bool]]:
        ...

    def write_process_session(self, device_id: str, volume: float, muted: bool, pid: int) -> bool:
        ...


class _WinCoreAudioBackend:
    """Direct, dependency-free Windows Core Audio COM backend scoped strictly to `pid`."""

    _OLE32 = None
    _OLE32_LOCK = threading.Lock()

    @classmethod
    def _get_ole32(cls):
        if cls._OLE32 is None:
            with cls._OLE32_LOCK:
                if cls._OLE32 is None:
                    ole32 = ctypes.WinDLL("ole32")
                    ole32.CoInitializeEx.argtypes = [c_void_p, ctypes.c_uint32]
                    ole32.CoInitializeEx.restype = ctypes.c_long
                    ole32.CoUninitialize.argtypes = []
                    ole32.CoUninitialize.restype = None
                    ole32.CoCreateInstance.argtypes = [
                        POINTER(_GUID),
                        c_void_p,
                        ctypes.c_uint32,
                        POINTER(_GUID),
                        POINTER(c_void_p),
                    ]
                    ole32.CoCreateInstance.restype = ctypes.c_long
                    ole32.CoTaskMemFree.argtypes = [c_void_p]
                    ole32.CoTaskMemFree.restype = None
                    cls._OLE32 = ole32
        return cls._OLE32

    @classmethod
    def _co_init(cls):
        ole32 = cls._get_ole32()
        hr = ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED)
        if hr in (_S_OK, _S_FALSE):
            return ole32, True
        if hr == _RPC_E_CHANGED_MODE:
            return ole32, False
        return None, False

    @classmethod
    def _iter_active_render_devices(cls, ole32):
        """Yield `(device_id, IMMDevice_ptr)` for every active render endpoint; caller releases ptr."""
        enum_ptr = c_void_p()
        coll_ptr = c_void_p()
        try:
            hr = ole32.CoCreateInstance(
                byref(_CLSID_MMDEVICE_ENUMERATOR),
                None,
                _CLSCTX_ALL,
                byref(_IID_IMMDEVICE_ENUMERATOR),
                byref(enum_ptr),
            )
            if hr < 0 or not enum_ptr.value:
                return

            # IMMDeviceEnumerator::EnumAudioEndpoints (vtable slot 3)
            hr = _com_vcall(
                enum_ptr, 3, ctypes.c_long, c_int, c_uint32, POINTER(c_void_p)
            )(enum_ptr, _E_RENDER, _DEVICE_STATE_ACTIVE, byref(coll_ptr))
            if hr < 0 or not coll_ptr.value:
                return

            count = c_uint32(0)
            # IMMDeviceCollection::GetCount (vtable slot 3)
            hr = _com_vcall(coll_ptr, 3, ctypes.c_long, POINTER(c_uint32))(coll_ptr, byref(count))
            if hr < 0 or count.value == 0:
                return

            for idx in range(min(int(count.value), 32)):
                dev_ptr = c_void_p()
                # IMMDeviceCollection::Item (vtable slot 4)
                hr = _com_vcall(
                    coll_ptr, 4, ctypes.c_long, c_uint32, POINTER(c_void_p)
                )(coll_ptr, idx, byref(dev_ptr))
                if hr < 0 or not dev_ptr.value:
                    continue
                id_ptr = c_wchar_p()
                try:
                    # IMMDevice::GetId (vtable slot 5)
                    hr_id = _com_vcall(dev_ptr, 5, ctypes.c_long, POINTER(c_wchar_p))(dev_ptr, byref(id_ptr))
                    if hr_id < 0 or not id_ptr.value:
                        _com_release(dev_ptr)
                        continue
                    dev_id = str(id_ptr.value)
                finally:
                    if id_ptr.value:
                        ole32.CoTaskMemFree(ctypes.cast(id_ptr, c_void_p))
                yield dev_id, dev_ptr
        finally:
            _com_release(coll_ptr)
            _com_release(enum_ptr)

    @staticmethod
    def _iter_pid_simple_volumes(dev_ptr: c_void_p, pid: int):
        """Yield AddRef'd ISimpleAudioVolume pointers matching `pid` on `dev_ptr`."""
        mgr_ptr = c_void_p()
        sess_enum = c_void_p()
        try:
            # IMMDevice::Activate (vtable slot 3)
            hr = _com_vcall(
                dev_ptr,
                3,
                ctypes.c_long,
                POINTER(_GUID),
                c_uint32,
                c_void_p,
                POINTER(c_void_p),
            )(dev_ptr, byref(_IID_IAUDIO_SESSION_MANAGER2), _CLSCTX_ALL, None, byref(mgr_ptr))
            if hr < 0 or not mgr_ptr.value:
                return

            # IAudioSessionManager2::GetSessionEnumerator (vtable slot 5)
            hr = _com_vcall(mgr_ptr, 5, ctypes.c_long, POINTER(c_void_p))(mgr_ptr, byref(sess_enum))
            if hr < 0 or not sess_enum.value:
                return

            scount = c_int(0)
            # IAudioSessionEnumerator::GetCount (vtable slot 3)
            hr = _com_vcall(sess_enum, 3, ctypes.c_long, POINTER(c_int))(sess_enum, byref(scount))
            if hr < 0 or scount.value <= 0:
                return

            target_pid = int(pid)
            pending: list[tuple[int, c_void_p]] = []
            for i in range(min(int(scount.value), 128)):
                ctrl1 = c_void_p()
                ctrl2 = c_void_p()
                try:
                    # IAudioSessionEnumerator::GetSession (vtable slot 4)
                    hr = _com_vcall(
                        sess_enum, 4, ctypes.c_long, c_int, POINTER(c_void_p)
                    )(sess_enum, i, byref(ctrl1))
                    if hr < 0 or not ctrl1.value:
                        continue
                    # IAudioSessionControl::GetState (vtable slot 3): 0=Inactive, 1=Active, 2=Expired
                    sess_state = c_int(0)
                    hr_st = _com_vcall(ctrl1, 3, ctypes.c_long, POINTER(c_int))(ctrl1, byref(sess_state))
                    if hr_st >= 0 and int(sess_state.value) == 2:
                        continue
                    # IUnknown::QueryInterface -> IAudioSessionControl2 (vtable slot 0)
                    hr = _com_vcall(
                        ctrl1, 0, ctypes.c_long, POINTER(_GUID), POINTER(c_void_p)
                    )(ctrl1, byref(_IID_IAUDIO_SESSION_CONTROL2), byref(ctrl2))
                    if hr < 0 or not ctrl2.value:
                        continue
                    spid = c_uint32(0)
                    # IAudioSessionControl2::GetProcessId (vtable slot 14)
                    # Note: AUDCLNT_S_NO_SINGLE_PROCESS (0x0889000D > 0) is a COM SUCCESS code!
                    hr = _com_vcall(ctrl2, 14, ctypes.c_long, POINTER(c_uint32))(ctrl2, byref(spid))
                    if hr < 0 or int(spid.value) != target_pid:
                        continue
                    # Matched BoTube's exact PID -> QueryInterface ISimpleAudioVolume
                    vol_ptr = c_void_p()
                    hr = _com_vcall(
                        ctrl1, 0, ctypes.c_long, POINTER(_GUID), POINTER(c_void_p)
                    )(ctrl1, byref(_IID_ISIMPLE_AUDIO_VOLUME), byref(vol_ptr))
                    if hr >= 0 and vol_ptr.value:
                        # Prefer Active (state=1) sessions ahead of Inactive (state=0)
                        prio = 0 if (hr_st >= 0 and int(sess_state.value) == 1) else 1
                        pending.append((prio, vol_ptr))
                finally:
                    _com_release(ctrl2)
                    _com_release(ctrl1)
            pending.sort(key=lambda item: item[0])
            try:
                while pending:
                    prio, vp = pending.pop(0)
                    yield (prio == 0), vp
            finally:
                for _, leftover in pending:
                    _com_release(leftover)
        finally:
            _com_release(sess_enum)
            _com_release(mgr_ptr)

    def read_process_sessions(self, pid: int) -> dict[str, tuple[float, bool]]:
        if sys.platform != "win32":
            return {}
        ole32, should_uninit = self._co_init()
        if ole32 is None:
            return {}
        found: dict[str, tuple[float, bool]] = {}
        try:
            for dev_id, dev_ptr in self._iter_active_render_devices(ole32):
                try:
                    active_readings: list[tuple[float, bool]] = []
                    inactive_readings: list[tuple[float, bool]] = []
                    for is_active, vol_ptr in self._iter_pid_simple_volumes(dev_ptr, pid):
                        try:
                            level = c_float(1.0)
                            muted = c_int(0)
                            # ISimpleAudioVolume::GetMasterVolume (slot 4) & GetMute (slot 6)
                            hr_v = _com_vcall(vol_ptr, 4, ctypes.c_long, POINTER(c_float))(vol_ptr, byref(level))
                            hr_m = _com_vcall(vol_ptr, 6, ctypes.c_long, POINTER(c_int))(vol_ptr, byref(muted))
                            if hr_v >= 0 and math.isfinite(level.value):
                                vol = max(0.0, min(1.0, float(level.value)))
                                is_muted = bool(muted.value) if hr_m >= 0 else False
                                (active_readings if is_active else inactive_readings).append((vol, is_muted))
                        finally:
                            _com_release(vol_ptr)
                    # Ignore stale Inactive sessions whenever any Active session exists on this device
                    pool = active_readings if active_readings else inactive_readings
                    if pool:
                        chosen = next((r for r in pool if r[0] < 0.995 or r[1]), pool[0])
                        found[dev_id] = chosen
                finally:
                    _com_release(dev_ptr)
        except Exception as err:
            logger.debug("WinCoreAudio read_process_sessions skipped: %s", err)
        finally:
            if should_uninit:
                try:
                    ole32.CoUninitialize()
                except Exception:
                    pass
        return found

    def write_process_session(self, device_id: str, volume: float, muted: bool, pid: int) -> bool:
        if sys.platform != "win32":
            return False
        ole32, should_uninit = self._co_init()
        if ole32 is None:
            return False
        applied = False
        try:
            for dev_id, dev_ptr in self._iter_active_render_devices(ole32):
                try:
                    if dev_id != device_id:
                        continue
                    clamped = max(0.0, min(1.0, float(volume)))
                    for _is_active, vol_ptr in self._iter_pid_simple_volumes(dev_ptr, pid):
                        try:
                            # ISimpleAudioVolume::SetMasterVolume (slot 3) & SetMute (slot 5)
                            hr_v = _com_vcall(vol_ptr, 3, ctypes.c_long, c_float, c_void_p)(vol_ptr, clamped, None)
                            hr_m = _com_vcall(vol_ptr, 5, ctypes.c_long, c_int, c_void_p)(vol_ptr, 1 if muted else 0, None)
                            if hr_v >= 0 and hr_m >= 0:
                                applied = True
                        finally:
                            _com_release(vol_ptr)
                    break
                finally:
                    _com_release(dev_ptr)
        except Exception as err:
            logger.debug("WinCoreAudio write_process_session skipped: %s", err)
        finally:
            if should_uninit:
                try:
                    ole32.CoUninitialize()
                except Exception:
                    pass
        return applied


class WindowsMixerMemory:
    """Remember and cleanly restore BoTube's per-device Windows Volume Mixer level."""

    def __init__(
        self,
        storage_path: Path,
        *,
        backend: MixerSessionBackend | None = None,
        pid: int | None = None,
        enabled: bool | None = None,
    ):
        self.path = Path(storage_path)
        self._backend: MixerSessionBackend = backend if backend is not None else _WinCoreAudioBackend()
        self._pid = int(pid if pid is not None else os.getpid())
        if enabled is None:
            # Skip live COM probing in headless offscreen tests unless explicitly enabled/mocked
            is_offscreen = os.environ.get("QT_QPA_PLATFORM", "").strip().lower() == "offscreen"
            self._enabled = (sys.platform == "win32") and (backend is not None or not is_offscreen)
        else:
            self._enabled = bool(enabled)
        self._lock = threading.Lock()
        self._saved_devices: dict[str, dict[str, object]] = self._load()
        self._restored_devices: set[str] = set()
        self._last_probe_mono: float = 0.0

    def _load(self) -> dict[str, dict[str, object]]:
        if not self.path.is_file():
            return {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return {}
            devs = raw.get("devices")
            if not isinstance(devs, dict):
                return {}
            clean: dict[str, dict[str, object]] = {}
            for dev_id, entry in devs.items():
                if not isinstance(dev_id, str) or not dev_id.strip() or not isinstance(entry, dict):
                    continue
                v = entry.get("volume")
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                    continue
                vol = max(0.0, min(1.0, float(v)))
                muted = bool(entry.get("muted", False))
                clean[dev_id] = {"volume": round(vol, 4), "muted": muted}
            return clean
        except Exception:
            return {}

    def has_pending_restore(self) -> bool:
        """True only if at least one saved device has a non-100% / muted level not yet handled."""
        if not self._enabled:
            return False
        with self._lock:
            for dev_id, entry in self._saved_devices.items():
                if dev_id in self._restored_devices:
                    continue
                vol = float(entry.get("volume", 1.0))
                muted = bool(entry.get("muted", False))
                if vol < 0.99 or muted:
                    return True
        return False

    def restore_if_reset(self, *, min_interval_sec: float = 0.0) -> int:
        """Restore saved Windows Volume Mixer level ONLY if Windows reset BoTube's session to 100% unmuted."""
        if not self._enabled or not self.has_pending_restore():
            return 0
        now = time.monotonic()
        with self._lock:
            if min_interval_sec > 0.0 and (now - self._last_probe_mono) < float(min_interval_sec):
                return 0
            self._last_probe_mono = now
        sessions = self._backend.read_process_sessions(self._pid)
        if not sessions:
            return 0
        to_write: list[tuple[str, float, bool]] = []
        with self._lock:
            for dev_id, (cur_vol, cur_muted) in sessions.items():
                if dev_id in self._restored_devices:
                    continue
                saved = self._saved_devices.get(dev_id)
                if not saved:
                    self._restored_devices.add(dev_id)
                    continue
                saved_vol = float(saved.get("volume", 1.0))
                saved_muted = bool(saved.get("muted", False))
                needs_restore = (saved_vol < 0.99 or saved_muted)
                windows_was_reset = (cur_vol >= 0.995 and not cur_muted)
                if needs_restore and windows_was_reset:
                    # Only mark restored AFTER write_process_session() succeeds so transient COM errors retry cleanly
                    to_write.append((dev_id, saved_vol, saved_muted))
                else:
                    # Session already has user-adjusted level or no restore needed; mark handled once
                    self._restored_devices.add(dev_id)
        restored = 0
        for dev_id, saved_vol, saved_muted in to_write:
            if self._backend.write_process_session(dev_id, saved_vol, saved_muted, self._pid):
                with self._lock:
                    self._restored_devices.add(dev_id)
                restored += 1
        return restored

    def snapshot_and_save(self) -> bool:
        """Read BoTube's current Windows Volume Mixer level(s) and persist atomically if changed."""
        if not self._enabled:
            return False
        sessions = self._backend.read_process_sessions(self._pid)
        if not sessions:
            return False
        changed = False
        payload: dict[str, object] | None = None
        with self._lock:
            for dev_id, (cur_vol, cur_muted) in sessions.items():
                # Never overwrite a saved non-default level before restore_if_reset has had a chance to run
                if dev_id not in self._restored_devices and dev_id in self._saved_devices:
                    saved = self._saved_devices[dev_id]
                    if (
                        cur_vol >= 0.995
                        and not cur_muted
                        and (float(saved.get("volume", 1.0)) < 0.99 or bool(saved.get("muted", False)))
                    ):
                        continue
                self._restored_devices.add(dev_id)
                new_entry = {"volume": round(max(0.0, min(1.0, float(cur_vol))), 4), "muted": bool(cur_muted)}
                old_entry = self._saved_devices.get(dev_id)
                if old_entry is None or abs(float(old_entry.get("volume", 1.0)) - float(new_entry["volume"])) >= 0.004 or bool(old_entry.get("muted", False)) != bool(new_entry["muted"]):
                    self._saved_devices[dev_id] = new_entry
                    changed = True
            if changed:
                # Cap device table cleanly to avoid unbounded growth over years of USB hotplugs
                if len(self._saved_devices) > 32:
                    keys_to_keep = list(self._saved_devices.keys())[-32:]
                    self._saved_devices = {k: self._saved_devices[k] for k in keys_to_keep}
                payload = {"version": 1, "devices": dict(self._saved_devices)}
        if not changed or payload is None:
            return False
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_bytes(self.path, json.dumps(payload, indent=2).encode("utf-8"))
            return True
        except OSError as err:
            logger.debug("Could not persist Windows Volume Mixer state: %s", err)
            return False


_ACTIVE_MIXER_LOCK = threading.Lock()
_ACTIVE_MIXER_MEMORY: WindowsMixerMemory | None = None


def set_active_win_mixer_memory(mem: WindowsMixerMemory | None) -> None:
    """Register the active process-wide WindowsMixerMemory instance (called by MainWindow)."""
    global _ACTIVE_MIXER_MEMORY
    with _ACTIVE_MIXER_LOCK:
        _ACTIVE_MIXER_MEMORY = mem


def notify_win_mixer_stream_opened() -> int:
    """Restore saved Windows Volume Mixer level the instant a Shared WASAPI stream opens."""
    with _ACTIVE_MIXER_LOCK:
        mem = _ACTIVE_MIXER_MEMORY
    if mem is None or not mem.has_pending_restore():
        return 0
    try:
        return mem.restore_if_reset()
    except Exception:
        return 0


def notify_win_mixer_stream_closing() -> bool:
    """Snapshot live Windows Volume Mixer level right before a Shared WASAPI stream closes."""
    with _ACTIVE_MIXER_LOCK:
        mem = _ACTIVE_MIXER_MEMORY
    if mem is None:
        return False
    try:
        return mem.snapshot_and_save()
    except Exception:
        return False
